import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import mapping_engine as me
from core.job import JobContext, OperationCancelled

TARGETS = [me.TargetColumn("Customer", ["Cust", "Client Name"], required=True),
           me.TargetColumn("Amount", ["Amt"]), me.TargetColumn("Region", [], default="N/A")]


def mapping(**kw):
    return me.MappingDefinition([me.TargetColumn(t.name, list(t.aliases), t.default, t.required) for t in TARGETS], **kw)


def wb(tmp_path, name, sheets):
    p = tmp_path / name
    wr.write_workbook(sheets, p, policy="overwrite")
    return p


F1 = pl.DataFrame({"cust": ["a", "b"], "AMT": [1, 2], "extra": [9, 9]})
F2 = pl.DataFrame({"Client_Name": ["c"], "Amount": [3.5], "Region": ["EU"]})


def opts(tmp_path, files, **kw):
    kw.setdefault("mapping", mapping())
    return me.MappingOptions(files=[str(f) for f in files], output_dir=str(tmp_path / "out"), **kw)


def test_normalize_and_map_frame():
    assert me.normalize(" Customer_Name ") == me.normalize("customer-NAME") == "customer name"
    assert me.normalize("Customer_Name", loose=False) == "customer_name"
    out, info = me.map_frame(F1, mapping())
    assert out.columns == ["Customer", "Amount", "Region"] and out["Customer"].to_list() == ["a", "b"]
    assert out["Region"].to_list() == ["N/A", "N/A"] and info.blanks == ["Region"] and info.unmapped == ["extra"]
    assert info.matches == {"Customer": "cust", "Amount": "AMT", "Region": None}


def test_priority_shadow_keep_and_suggestions():
    df = pl.DataFrame({"Cust": [1], "Customer": [2], "Amnt": [3], "zzz": [4]})
    out, info = me.map_frame(df, mapping(unmapped="keep"))
    assert out["Customer"].to_list() == [2]                       # the target name wins over an alias
    assert info.shadowed == ["Cust"] and info.suggestions == {"Amnt": "Amount"}
    assert out.columns == ["Customer", "Amount", "Region", "Cust", "Amnt", "zzz"]
    df2 = pl.DataFrame({"client_name": [1]})
    assert me.map_frame(df2, mapping())[0]["Customer"].to_list() == [1]                 # loose: _ equals a space
    assert me.map_frame(df2, mapping(loose_match=False))[0]["Customer"].to_list() == [None]   # strict: only case ignored
    out, _ = me.map_frame(pl.DataFrame({"customer": [1], "Cust": [2]}), mapping(unmapped="keep"))
    assert out.columns[-1] == "Cust" and out["Customer"].to_list() == [1]
    clash = pl.DataFrame({"Amount": [1], "amount": [2]})
    out, info = me.map_frame(clash, mapping(unmapped="keep"))
    assert out.columns[-1] == "amount_2" and info.shadowed == ["amount"]


def test_required_and_empty_frame():
    _, info = me.map_frame(pl.DataFrame({"Amount": [1]}), mapping())
    assert info.missing_required == ["Customer"]
    out, _ = me.map_frame(pl.DataFrame({"cust": []}, schema={"cust": pl.String}), mapping())
    assert out.height == 0 and out.width == 3


def test_validate_mapping():
    for m, msg in [(me.MappingDefinition([]), "at least one"),
                   (me.MappingDefinition([me.TargetColumn(" ")]), "needs a name"),
                   (me.MappingDefinition([me.TargetColumn("A", ["x"]), me.TargetColumn("B", ["X "])]), "both"),
                   (me.MappingDefinition([me.TargetColumn("A"), me.TargetColumn("a")]), "twice"),
                   (me.MappingDefinition([me.TargetColumn("A", [""])]), "empty alias"),
                   (me.MappingDefinition([me.TargetColumn("A")], unmapped="x"), "dropped or kept")]:
        with pytest.raises(me.MappingConfigError, match=msg):
            me.validate_mapping(m)


def test_suggest_mapping_and_files(tmp_path):
    m = me.suggest_mapping([["Customer", "Amt"], ["customer ", "Total"], ["CUSTOMER_", "Amt"]])
    assert [t.name for t in m.targets] == ["Customer", "Amt", "Total"]
    assert m.targets[0].aliases == ["customer ", "CUSTOMER_"] and m.targets[1].aliases == []
    path = me.save_mapping_file(tmp_path / "m.json", mapping())
    back = me.load_mapping_file(path)
    assert back == mapping() and back.targets[0].required
    (tmp_path / "bad.json").write_text("{}")
    with pytest.raises(me.MappingConfigError, match="not an ExcelWorks"):
        me.load_mapping_file(tmp_path / "bad.json")
    with pytest.raises(me.MappingConfigError, match="could not be read"):
        me.load_mapping_file(tmp_path / "nope.json")
    o = opts(tmp_path, [])
    assert me.MappingOptions.from_dict(o.to_dict()) == o


def test_plan_reports_and_writes_nothing(tmp_path):
    f1, f2 = wb(tmp_path, "f1.xlsx", {"S": F1}), wb(tmp_path, "f2.xlsx", {"S": F2})
    p = me.plan_mapping(opts(tmp_path, [f1, f2]))
    assert not (tmp_path / "out").exists() and p.can_run and p.total_rows == 3
    assert [u["file"] for u in p.units] == ["f1.xlsx", "f2.xlsx"]
    assert p.units[0]["mapped"] == "2 / 3" and p.units[0]["blank"] == "Region" and p.units[0]["unmapped"] == "extra"
    assert p.matrix.columns == ["Target", "f1.xlsx", "f2.xlsx"]
    assert p.matrix["f1.xlsx"].to_list() == ["cust", "AMT", "— (blank)"]
    assert p.preview.columns == ["Customer", "Amount", "Region"] and "2 file(s)" in p.summary()
    assert [x.name for x in p.output_paths] == ["f1_mapped.xlsx", "f2_mapped.xlsx"]


def test_execute_separate_xlsx_all_sheets(tmp_path):
    f1 = wb(tmp_path, "f1.xlsx", {"A": F1, "B": F1.head(1)})
    f2 = wb(tmp_path, "f2.xlsx", {"S": F2})
    before = f1.read_bytes()
    p = me.plan_mapping(opts(tmp_path, [f1, f2], sheets="all"))
    assert len(p.units) == 3 and p.total_rows == 4
    res = me.execute_mapping(JobContext(), p)
    assert len(res.output_files) == 2 and res.data.rows == 4
    assert [s.name for s in rd.list_sheets(res.output_files[0])] == ["A", "B"]
    assert rd.read_table(res.output_files[0], "A").columns == ["Customer", "Amount", "Region"]
    assert f1.read_bytes() == before


def test_execute_separate_csv_one_file_per_sheet(tmp_path):
    f1 = wb(tmp_path, "f1.xlsx", {"A": F1, "B": F1.head(1)})
    p = me.plan_mapping(opts(tmp_path, [f1], sheets="all", output_format="csv"))
    assert [x.name for x in p.output_paths] == ["f1_A_mapped.csv", "f1_B_mapped.csv"]
    res = me.execute_mapping(JobContext(), p)
    assert [rd.read_table(f).height for f in res.output_files] == [2, 1]


def test_combined_with_source_columns_and_types(tmp_path):
    f1 = wb(tmp_path, "f1.xlsx", {"S": F1})
    f2 = wb(tmp_path, "f2.xlsx", {"S": pl.DataFrame({"Client Name": ["c"], "Amount": ["n/a"]})})
    p = me.plan_mapping(opts(tmp_path, [f1, f2], output_mode="combined", add_source_file=True, add_source_sheet=True,
                             output_name="all"))
    assert any("mixed types" in w and "Amount" in w for w in p.warnings)
    res = me.execute_mapping(JobContext(), p)
    out = rd.read_table(res.output_files[0])
    assert out["Customer"].to_list() == ["a", "b", "c"] and out["Amount"].to_list() == ["1", "2", "n/a"]
    assert out["Source File"].to_list() == ["f1.xlsx", "f1.xlsx", "f2.xlsx"] and out["Source Sheet"].to_list() == ["S"] * 3
    assert res.output_files[0].endswith("all.xlsx")
    with pytest.raises(me.MappingConfigError, match="source column"):
        me.plan_mapping(opts(tmp_path, [f1], output_mode="combined", add_source_file=True, source_file_column="amount"))


def test_bad_and_required_files(tmp_path):
    good = wb(tmp_path, "good.xlsx", {"S": F1})
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"nope")
    nocust = wb(tmp_path, "nocust.xlsx", {"S": pl.DataFrame({"Amount": [1]})})
    with pytest.raises(me.MappingConfigError, match="bad.xlsx"):
        me.plan_mapping(opts(tmp_path, [good, bad], on_error="stop"))
    p = me.plan_mapping(opts(tmp_path, [good, bad, nocust]))
    assert p.skipped == ["bad.xlsx", "nocust.xlsx"] and len(p.units) == 1
    assert any("required column" in w for w in p.warnings)
    with pytest.raises(me.MappingConfigError, match="None of the files"):
        me.plan_mapping(opts(tmp_path, [bad]))


def test_output_names_conflicts_and_policies(tmp_path):
    d1, d2 = tmp_path / "d1", tmp_path / "d2"
    d1.mkdir(), d2.mkdir()
    a, b = wb(d1, "same.xlsx", {"S": F1}), wb(d2, "same.xlsx", {"S": F2})
    p = me.plan_mapping(opts(tmp_path, [a, b]))
    assert [x.name for x in p.output_paths] == ["same_mapped.xlsx", "same_mapped_2.xlsx"]
    out = tmp_path / "out"
    out.mkdir()
    (out / "same_mapped.xlsx").write_bytes(b"x")
    p = me.plan_mapping(opts(tmp_path, [a], overwrite="error"))
    assert p.conflict and not p.can_run
    with pytest.raises(FileExistsError):
        me.execute_mapping(JobContext(), p)
    p = me.plan_mapping(opts(tmp_path, [a]))
    assert p.output_paths[0].name == "same_mapped_1.xlsx"


def test_changed_source_cancel_and_cleanup(tmp_path, monkeypatch):
    f1, f2 = wb(tmp_path, "f1.xlsx", {"S": F1}), wb(tmp_path, "f2.xlsx", {"S": F2})
    p = me.plan_mapping(opts(tmp_path, [f1, f2]))
    wr.write_workbook({"S": F1.head(1)}, f2, policy="overwrite")
    with pytest.raises(me.MappingError, match="changed"):
        me.execute_mapping(JobContext(), p)
    p = me.plan_mapping(opts(tmp_path, [f1, f2]))
    calls = {"n": 0}
    real = me.write_workbook

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise me.WriteError("disk full")
        return real(*a, **k)

    monkeypatch.setattr(me, "write_workbook", flaky)
    with pytest.raises(me.MappingError, match="disk full"):
        me.execute_mapping(JobContext(), p)
    assert not list((tmp_path / "out").glob("*.xlsx"))            # the first file was removed again
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        me.plan_mapping(opts(tmp_path, [f1]), ctx)


def test_validation_errors(tmp_path):
    f1 = wb(tmp_path, "f1.xlsx", {"S": F1})
    for kw, msg in [({"files": []}, "at least one file"), ({"sheets": "x"}, "first or all"),
                    ({"output_mode": "x"}, "separate or combined"), ({"on_error": "x"}, "skip or stop"),
                    ({"output_format": "doc"}, "Unknown output"), ({"output_dir": ""}, "output folder")]:
        o = opts(tmp_path, [f1])
        for k, v in kw.items():
            setattr(o, k, v)
        with pytest.raises(me.MappingConfigError, match=msg):
            me.plan_mapping(o)
