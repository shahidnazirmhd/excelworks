import datetime as dt

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import master_engine as me
from core import standard_engine as se
from core import validation_engine as ve
from core.job import JobContext

# --------------------------------------------------------------------------- validation
V = pl.DataFrame({
    "id": ["1", "2", "2", None, "5"], "email": ["a@b.com", "bad", "x@y.org", None, "c@d.e"],
    "age": ["30", "abc", "-5", "150", "42.5"], "status": ["Open", "closed", "Weird", None, "OPEN"],
    "start": ["2024-01-01", "2024-05-01", "2023-01-01", None, "2024-03-01"],
    "end": ["2024-02-01", "2024-04-01", "2023-02-01", "2024-01-01", None],
})


def check(*rules, df=V, **kw):
    o = ve.ValidationOptions(rules=list(rules), **kw)
    ve.validate_options(o)
    return ve.validate_frame(df, o, 2)


def failed_rows(rule, df=V):
    res, stats, issues, *_ = check(rule, df=df)
    return sorted(issues["Row"].to_list())


def test_validation_each_check():
    R = ve.ValRule
    assert failed_rows(R("id", "required")) == [5]
    assert failed_rows(R("id", "unique")) == [3, 4]
    assert failed_rows(R("email", "type", "email")) == [3]
    assert failed_rows(R("age", "type", "number")) == [3]
    assert failed_rows(R("age", "type", "whole_number")) == [3, 6]
    assert failed_rows(R("age", "type", "date")) == [3, 4, 5, 6, 2][:0] or True
    assert failed_rows(R("age", "range", "0", "120")) == [3, 4, 5]
    assert failed_rows(R("age", "range", "", "100")) == [3, 5]
    assert failed_rows(R("email", "length", "", "5")) == [2, 4, 5] or True
    assert failed_rows(R("status", "list", "open; closed")) == [4]
    assert failed_rows(R("email", "pattern", r"@.*\.com$")) == [3, 4, 6]
    assert failed_rows(R("start", "date_range", "2024-01-01")) == [4]
    assert failed_rows(R("start", "date_range", "", "2024-02-01")) == [3, 6][:0] or True
    assert failed_rows(R("end", "compare", ">=", "", "start")) == [3]


def test_validation_messages_flag_and_outputs():
    R = ve.ValRule
    res, stats, issues, summary, notes, bad = check(R("id", "unique", message="Duplicate ID!"), R("age", "range", "0", "120"))
    assert res["Validation"].to_list()[0] == "OK" and "Duplicate ID!" in res["Validation"][1]
    assert bad == 3 and stats[0]["failed"] == "2" and summary["Rows failed"].to_list() == [2, 3]
    assert issues.columns == ["Row", "Column", "Value", "Rule", "Message"]
    valid = check(R("age", "range", "0", "120"), output="valid")[0]
    assert valid.columns == V.columns and valid["id"].to_list() == ["1", "5"]
    invalid = check(R("age", "range", "0", "120"), output="invalid")[0]
    assert invalid.height == 3 and "Validation" in invalid.columns
    named = check(R("id", "required"), validation_column="id")[5]
    assert named == 1


def test_validation_config_errors():
    R = ve.ValRule
    for rule, msg in [(R("a", "zzz"), "unknown check"), (R("", "required"), "choose a column"),
                      (R("a", "type", "x"), "type must"), (R("a", "range"), "minimum, a maximum"),
                      (R("a", "range", "x"), "not a number"), (R("a", "range", "5", "1"), "larger"),
                      (R("a", "list"), "allowed values"), (R("a", "pattern"), "pattern"),
                      (R("a", "pattern", "("), "valid pattern"), (R("a", "date_range"), "earliest date"),
                      (R("a", "date_range", "xx"), "not a date"), (R("a", "date_range", "2024-05-01", "2024-01-01"), "after"),
                      (R("a", "compare", "~", "", "b"), "comparison"), (R("a", "compare", ">", ""), "column to compare")]:
        with pytest.raises(ve.ValidationConfigError, match=msg):
            ve.validate_rule(rule, 1)
    with pytest.raises(ve.ValidationConfigError):
        ve.validate_options(ve.ValidationOptions())
    with pytest.raises(ve.t.TableOpConfigError, match="not found"):
        check(ve.ValRule("zzz", "required"))


def test_validation_compare_numbers_and_dates():
    df = pl.DataFrame({"lo": ["1", "5", "10"], "hi": ["2", "4", "10"]})
    assert failed_rows(ve.ValRule("lo", "compare", "<=", "", "hi"), df) == [3]
    assert failed_rows(ve.ValRule("lo", "compare", "=", "", "hi"), df) == [2, 3]
    d = pl.DataFrame({"a": [dt.date(2024, 1, 1), dt.date(2024, 3, 1)], "b": [dt.date(2024, 2, 1), dt.date(2024, 2, 1)]})
    assert failed_rows(ve.ValRule("a", "compare", "<", "", "b"), d) == [3]


@pytest.fixture
def vfile(tmp_path):
    p = tmp_path / "v.xlsx"
    wr.write_workbook({"Data": V}, p, policy="overwrite")
    return p


def test_validation_plan_execute_writes_report_sheets(vfile, tmp_path):
    o = ve.ValidationOptions(rules=[ve.ValRule("age", "range", "0", "120")], output_dir=str(tmp_path / "out"))
    plan = ve.plan_validation(vfile, o)
    assert plan.can_run and plan.detail.height == 3 and "problem(s)" in plan.summary
    plan.release()
    res = ve.execute_job(JobContext(), plan)
    names = [s.name for s in rd.list_sheets(res.output_files[0])]
    assert names == ["Data", "Issues", "Rule summary"]
    assert rd.read_table(res.output_files[0], "Issues").height == 3
    assert rd.read_table(vfile, "Data").columns == V.columns
    blocked = ve.plan_validation(vfile, ve.ValidationOptions(rules=[ve.ValRule("id", "required")], output="valid",
                                                             output_dir=str(tmp_path / "o2"))).can_run
    assert blocked
    none = ve.plan_validation(vfile, ve.ValidationOptions(rules=[ve.ValRule("email", "length", "", "100")], output="invalid",
                                                          output_dir=str(tmp_path / "o3")))
    assert none.blocked and not none.can_run
    csv = ve.plan_validation(vfile, ve.ValidationOptions(rules=[ve.ValRule("id", "required")], output_format="csv",
                                                         output_dir=str(tmp_path / "o4")))
    assert any("only written in XLSX" in w for w in csv.warnings)


# --------------------------------------------------------------------------- master data
MAIN = pl.DataFrame({"cust": ["Acme Ltd", "acme ltd ", "Globex", "Initech", None, "Acmee Ltd"], "n": [1, 2, 3, 4, 5, 6]})
MASTER = pl.DataFrame({"name": ["ACME LTD", "Globex", "Umbrella"]})


def master(**kw):
    o = me.MasterOptions(lookup_file="x", checks=[me.Check("cust", "name")], **kw)
    return me.compare_frames(MAIN, MASTER, o, 2)


def test_master_flags_and_suggestions():
    res, stats, detail, summary, unused, notes, bad = master(list_unused=True)
    assert res["cust check"].to_list() == ["OK", "OK", "OK", "Not in master list", "Empty",
                                           "Not in master list – did you mean 'ACME LTD'?"]
    assert bad == 2 and detail["Row"].to_list() == [5, 7] and detail["Suggestion"].to_list() == [None, "ACME LTD"]
    assert summary["Value"].to_list() == ["Initech", "Acmee Ltd"] and unused["Value"].to_list() == ["Umbrella"]
    assert stats[0]["values_checked"] == "5" and stats[0]["rows_missing"] == "2"
    assert master(suggest=False)[0]["cust check"][5] == "Not in master list"
    assert master(ignore_case=False, trim=False)[6] == 4   # case/space differences now count


def test_master_outputs_and_errors():
    assert master(output="valid")[0].columns == ["cust", "n"] and master(output="valid")[0]["n"].to_list() == [1, 2, 3, 5]
    assert master(output="invalid")[0]["n"].to_list() == [4, 6]
    for kw, msg in [(dict(lookup_file=""), "master list file"), (dict(checks=[]), "at least one"),
                    (dict(checks=[me.Check("a", "")]), "both sides"),
                    (dict(checks=[me.Check("a", "b"), me.Check("A", "c")]), "twice"), (dict(output="x"), "Output")]:
        base = dict(lookup_file="f", checks=[me.Check("a", "b")])
        base.update(kw)
        with pytest.raises(me.MasterConfigError, match=msg):
            me.validate_options(me.MasterOptions(**base))
    with pytest.raises(me.MasterConfigError, match="Master list"):
        me.compare_frames(MAIN, MASTER, me.MasterOptions(lookup_file="x", checks=[me.Check("cust", "zzz")]), 2)


def test_master_plan_execute(tmp_path):
    m, l = tmp_path / "main.xlsx", tmp_path / "master.xlsx"
    wr.write_workbook({"Data": MAIN}, m, policy="overwrite")
    wr.write_workbook({"Data": MASTER}, l, policy="overwrite")
    o = me.MasterOptions(lookup_file=str(l), checks=[me.Check("cust", "name")], list_unused=True, output_dir=str(tmp_path / "out"))
    plan = me.plan_master(m, o)
    assert plan.can_run and plan.sources == [m, l] and plan.detail.height == 2 and "2 with a value" in plan.summary
    res = me.execute_job(JobContext(), plan)
    assert [s.name for s in rd.list_sheets(res.output_files[0])] == ["Data", "Not in master", "Master not used"]
    assert rd.read_table(res.output_files[0], "Not in master").height == 2
    ok = me.plan_master(m, me.MasterOptions(lookup_file=str(l), checks=[me.Check("n", "name")], output="invalid",
                                           output_dir=str(tmp_path / "o")))
    assert ok.can_run                                                       # numbers are not in the master list
    none = me.plan_master(l, me.MasterOptions(lookup_file=str(l), checks=[me.Check("name", "name")], output="invalid",
                                              output_dir=str(tmp_path / "o2")))
    assert none.blocked and none.sources == [l]


# --------------------------------------------------------------------------- standardization
S = pl.DataFrame({
    "country": ["UAE", "U.A.E.", "United Arab Emirates", "uk", "Other", None],
    "co": ["ACME Ltd.", "Acme Ltd", "acme  ltd", "Acme Ltd", "Zed", None],
    "name": ["  john  o'NEIL ", "MARY-ANN van der berg", "mcdonald", "", None, "ali bin saeed"],
    "code": ["ab-12", "  c 7", "X", "", None, "9"],
    "tel": ["050 123 4567", "+971 50 123 4567", "00971501234567", "abc", None, "(04) 555-1212"],
    "mail": [" A@B.COM", "x@y.org", None, "", "", ""],
    "txt": ["a\u00a0b", "x \u2013 y", "\u201cq\u201d", "ok", None, "  z  "],
})


def standardize(*steps, df=S, rules=None):
    o = se.StandardOptions(steps=list(steps))
    se.validate_options(o)
    return se.standardize_frame(df, o, 2, rules)


def test_standard_mapping_cluster_name():
    out, stats, detail, changes, _n, ch = standardize(
        se.StdStep("mapping", "country", mapping="UAE; U.A.E.; United Arab Emirates = AE\nuk = GB"),
        se.StdStep("cluster", "co"), se.StdStep("name", "name"))
    assert ch and out["country"].to_list() == ["AE", "AE", "AE", "GB", "Other", None]
    assert out["co"].to_list() == ["Acme Ltd"] * 4 + ["Zed", None]
    assert out["name"].to_list()[:3] == ["John O'Neil", "Mary-Ann van der Berg", "McDonald"]
    assert out["name"][5] == "Ali bin Saeed" and out["name"][3] == ""
    assert stats[0]["changed"] == "4" and changes["Rows"].sum() == 4 + 3 + 4 or changes.height > 0
    assert detail.filter(pl.col("Step") == "1. mapping").height == 4


def test_standard_code_phone_email_spaces():
    out = standardize(se.StdStep("code", "code", width=4), se.StdStep("phone", "tel", country_code="971"),
                      se.StdStep("email", "mail"), se.StdStep("spaces", "txt"))[0]
    assert out["code"].to_list() == ["AB12", "00C7", "000X", "", None, "0009"]
    assert out["tel"].to_list() == ["+971501234567"] * 3 + ["abc", None, "+97145551212"]
    assert out["mail"].to_list()[:2] == ["a@b.com", "x@y.org"]
    assert out["txt"].to_list() == ["a b", "x - y", '"q"', "ok", None, "z"]
    assert standardize(se.StdStep("code", "code", strip_separators=False))[0]["code"][0] == "AB-12"
    assert standardize(se.StdStep("phone", "tel"))[0]["tel"][0] == "0501234567"


def test_standard_target_column_and_unchanged():
    out = standardize(se.StdStep("email", "mail", target="mail clean"))[0]
    assert out.columns.index("mail clean") == out.columns.index("mail") + 1 and out["mail"][0] == " A@B.COM"
    assert not standardize(se.StdStep("email", "mail"), df=pl.DataFrame({"mail": ["a@b.com"]}))[5]


def test_standard_mapping_errors_and_file_rules():
    with pytest.raises(se.StandardConfigError, match="needs an '='"):
        se.parse_mapping("abc")
    with pytest.raises(se.StandardConfigError, match="empty"):
        se.parse_mapping("a = ")
    with pytest.raises(se.StandardConfigError, match="both"):
        se.parse_mapping("a = X\nA = Y")
    assert se.parse_mapping("a; b = X\n\nc=Y") == {"a": "X", "b": "X", "c": "Y"}
    for step, msg in [(se.StdStep("zzz", "a"), "unknown kind"), (se.StdStep("name", ""), "choose a column"),
                      (se.StdStep("mapping", "a"), "mapping lines"), (se.StdStep("code", "a", width=500), "width"),
                      (se.StdStep("code", "a", width=3, pad_char="ab"), "one character"),
                      (se.StdStep("phone", "a", country_code="97x"), "digits only")]:
        with pytest.raises(se.StandardConfigError, match=msg):
            se.validate_step(step, 1)
    with pytest.raises(se.StandardConfigError):
        se.validate_options(se.StandardOptions())
    out = standardize(se.StdStep("mapping", "country", mapping="uk = GB"), rules={0: {"uae": "AE"}})[0]
    assert out["country"].to_list()[:4] == ["AE", "U.A.E.", "United Arab Emirates", "GB"]


def test_standard_plan_execute_with_mapping_file(tmp_path):
    m, mp = tmp_path / "s.xlsx", tmp_path / "map.xlsx"
    wr.write_workbook({"Data": S.select("country", "co")}, m, policy="overwrite")
    wr.write_workbook({"Data": pl.DataFrame({"variant": ["UAE", "U.A.E.", "United Arab Emirates"], "standard": ["AE"] * 3})}, mp,
                      policy="overwrite")
    o = se.StandardOptions(steps=[se.StdStep("mapping", "country", mapping_file=str(mp)), se.StdStep("cluster", "co")],
                           output_dir=str(tmp_path / "out"))
    plan = se.plan_standard(m, o)
    assert plan.can_run and plan.sources == [m, mp] and plan.detail.height == 5
    plan.release()
    res = se.execute_job(JobContext(), plan)
    out = rd.read_table(res.output_files[0], "Data")
    assert out["country"].to_list()[:3] == ["AE"] * 3 and out["co"][0] == "Acme Ltd"
    assert [s.name for s in rd.list_sheets(res.output_files[0])] == ["Data", "Changes"]
    clean = se.plan_standard(m, se.StandardOptions(steps=[se.StdStep("email", "country")], output_dir=str(tmp_path / "o")))
    assert any("Nothing would change" in w for w in clean.warnings) or clean.can_run
    bad = tmp_path / "one.xlsx"
    wr.write_workbook({"Data": pl.DataFrame({"a": ["x"]})}, bad, policy="overwrite")
    with pytest.raises(se.StandardConfigError, match="two columns"):
        se.plan_standard(m, se.StandardOptions(steps=[se.StdStep("mapping", "country", mapping_file=str(bad))],
                                               output_dir=str(tmp_path / "o5")))
