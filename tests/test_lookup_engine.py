import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import lookup_engine as le
from core.job import JobContext

MAIN = pl.DataFrame({"id": ["1", "2 ", "x", None, "1"], "name": ["a", "b", "c", "d", "e"]})
LK = pl.DataFrame({"code": ["1", "2", "2", "9", None], "city": ["Paris", "Rome", "Oslo", "Lima", "Nowhere"],
                   "name": ["n1", "n2", "n3", "n9", "n0"]})


def join(main=MAIN, lk=LK, keys=(("id", "code"),), **kw):
    o = le.LookupOptions(keys=[le.KeyPair(*k) for k in keys], **kw)
    return le.join_frames(main, lk, o, 2)


def test_left_join_duplicates_first_and_name_clash():
    res, stats, detail, notes = join()
    assert res.columns == ["id", "name", "city", "name (lookup)"] and res.height == 5
    assert res["city"].to_list() == ["Paris", "Rome", None, None, "Paris"]
    assert res["name (lookup)"].to_list()[:2] == ["n1", "n2"]
    assert {r["item"]: r["value"] for r in stats}["Rows not found"] == "2"
    assert detail.to_dicts() == [{"Row": 4, "id": "x"}, {"Row": 5, "id": None}]
    assert any("first record" in n for n in notes)


def test_duplicates_policies():
    assert join(duplicates="last")[0]["city"][1] == "Oslo"
    res = join(duplicates="all", join_type="inner", status_column=True)[0]
    assert res["city"].to_list() == ["Paris", "Rome", "Oslo", "Paris"] and set(res["Lookup status"]) == {"Found"}
    with pytest.raises(le.LookupConfigError, match="more than once"):
        join(duplicates="error")


def test_inner_anti_and_full():
    assert join(join_type="inner")[0]["name"].to_list() == ["a", "b", "e"]
    anti = join(join_type="anti")[0]
    assert anti.columns == ["id", "name"] and anti["name"].to_list() == ["c", "d"]
    full = join(join_type="full", status_column=True, bring=["city"])[0]
    assert full.height == 7 and full["Lookup status"].to_list()[-2:] == ["Only in lookup table"] * 2
    assert full["id"].to_list()[-2] == "9" and full["city"].to_list()[-2:] == ["Lima", "Nowhere"]


def test_bring_subset_status_and_suffix():
    res = join(bring=["city"], status_column=True)[0]
    assert res.columns == ["id", "name", "city", "Lookup status"]
    assert res["Lookup status"].to_list() == ["Found", "Found", "Not found", "Not found", "Found"]
    assert join(suffix=" - L")[0].columns[-1] == "name - L"


def test_multi_key_case_and_numeric_match():
    main = pl.DataFrame({"a": ["x", "X ", "y"], "b": [1, 2, 1], "v": [10, 20, 30]})
    lk = pl.DataFrame({"A": ["x", "x", "y"], "B": [1.0, 2.0, 1.0], "w": ["p", "q", "r"]})
    res = le.join_frames(main, lk, le.LookupOptions(keys=[le.KeyPair("a", "A"), le.KeyPair("b", "B")]), 2)[0]
    assert res["w"].to_list() == ["p", "q", "r"]
    res = le.join_frames(main, lk, le.LookupOptions(keys=[le.KeyPair("a", "A")], ignore_case=False, trim=False,
                                                     duplicates="first"), 2)[0]
    assert res["w"].to_list() == ["p", None, "r"]


def test_errors():
    for kw, msg in [(dict(lookup_file=""), "lookup file"), (dict(keys=[]), "key columns"),
                    (dict(keys=[le.KeyPair("a", "")]), "both sides"), (dict(join_type="x"), "join type"),
                    (dict(duplicates="x"), "Duplicates"), (dict(suffix=" "), "suffix")]:
        base = dict(lookup_file="f.xlsx", keys=[le.KeyPair("a", "b")])
        base.update(kw)
        with pytest.raises(le.LookupConfigError, match=msg):
            le.validate_options(le.LookupOptions(**base))
    with pytest.raises(le.LookupConfigError, match="Lookup table"):
        join(keys=(("id", "zzz"),))
    with pytest.raises(le.t.TableOpConfigError, match="not found"):
        join(keys=(("zzz", "code"),))
    with pytest.raises(le.LookupConfigError, match="no lookup columns"):
        join(lk=pl.DataFrame({"code": ["1"]}))
    assert le.LookupOptions.from_dict(le.LookupOptions(keys=[le.KeyPair("a", "b")]).to_dict()).keys[0].lookup == "b"


@pytest.fixture
def files(tmp_path):
    m, l = tmp_path / "main.xlsx", tmp_path / "lookup.xlsx"
    wr.write_workbook({"Data": MAIN}, m, policy="overwrite")
    wr.write_workbook({"Data": LK, "Other": pl.DataFrame({"q": [1]})}, l, policy="overwrite")
    return m, l


def opts(tmp_path, lookup, **kw):
    kw.setdefault("keys", [le.KeyPair("id", "code")])
    return le.LookupOptions(lookup_file=str(lookup), output_dir=str(tmp_path / "out"), **kw)


def test_plan_execute_both_files_untouched(files, tmp_path):
    m, l = files
    plan = le.plan_lookup(m, opts(tmp_path, l, bring=["city"]))
    assert plan.can_run and plan.sources == [m, l] and plan.detail.height == 2 and not (tmp_path / "out").exists()
    assert "2 not found" in plan.summary
    res = le.execute_job(JobContext(), plan)
    out = rd.read_table(res.output_files[0], "Data")
    assert out["city"].to_list() == ["Paris", "Rome", None, None, "Paris"]
    assert rd.read_table(m, "Data").columns == ["id", "name"] and rd.read_table(l, "Data").height == 5


def test_lookup_sheet_header_and_same_file_and_changed_source(files, tmp_path):
    m, l = files
    o = opts(tmp_path, l, lookup_sheet="Other")
    with pytest.raises(le.LookupConfigError, match="Lookup table"):
        le.plan_lookup(m, o)
    plan = le.plan_lookup(m, opts(tmp_path, m, keys=[le.KeyPair("id", "id")], bring=["name"]))
    assert any("same worksheet" in w for w in plan.warnings) and plan.sources == [m]
    plan = le.plan_lookup(m, opts(tmp_path, l, bring=["city"], output_name="rel"))
    plan.release()
    wr.write_workbook({"Data": LK.head(2)}, l, policy="overwrite")
    with pytest.raises(le.t.TableOpError, match="changed"):
        le.execute_job(JobContext(), plan)
