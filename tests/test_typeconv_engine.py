import datetime as dt

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import typeconv_engine as te
from core.job import JobContext, OperationCancelled


def conv(values, to, name="c", **kw):
    o = te.TypeConvOptions(conversions=[te.Conversion(name, to)], **kw)
    out, amb = te.convert_series(pl.Series(name, values), to, o)
    return out, amb


def test_numbers_from_text():
    out, _ = conv(["1,250.50", "$40", "(100)", "25-", " 7 ", "", None, "abc", "inf", "nan", "1e3", "0x10"], "decimal")
    assert out.to_list() == [1250.5, 40.0, -100.0, -25.0, 7.0, None, None, None, None, None, 1000.0, None]
    out, _ = conv(["1.234,56", "7,5"], "decimal", decimal_separator=",", thousands_separator=".")
    assert out.to_list() == [1234.56, 7.5]
    out, _ = conv(["1 250"], "decimal", thousands_separator="")
    assert out.to_list() == [1250.0]                                  # spaces are always dropped


def test_integer_must_be_whole():
    out, _ = conv(["1,250", "(40)", "3.0", "3.5", "x"], "integer")
    assert out.to_list() == [1250, -40, 3, None, None] and out.dtype == pl.Int64
    out, _ = conv([1.0, 2.5, 3.0], "integer")
    assert out.to_list() == [1, None, 3]
    out, _ = conv([1, 2], "decimal")
    assert out.dtype == pl.Float64 and out.to_list() == [1.0, 2.0]


def test_dates_from_text_and_formats():
    vals = ["2024-03-31", "31/03/2024", "31.03.2024", "31 Mar 2024", "March 31, 2024", "2024-03-31 14:30:00", "nope", ""]
    out, amb = conv(vals, "date")
    assert out.to_list() == [dt.date(2024, 3, 31)] * 6 + [None, None] and out.dtype == pl.Date and amb == 0
    out, _ = conv(vals, "datetime")
    assert out[0] == dt.datetime(2024, 3, 31) and out[5] == dt.datetime(2024, 3, 31, 14, 30)
    out, _ = conv(["31|03|24"], "date", date_format="%d|%m|%y")
    assert out.to_list() == [dt.date(2024, 3, 31)]
    out, _ = conv(["2024-03-31"], "date", date_format="%d/%m/%Y")
    assert out.to_list() == [None]                                    # a given format is strict


def test_day_first_and_ambiguity():
    out, amb = conv(["03/04/2024", "13/04/2024", "04/13/2024"], "date")
    assert out.to_list() == [dt.date(2024, 4, 3), dt.date(2024, 4, 13), dt.date(2024, 4, 13)] and amb == 1
    out, amb = conv(["03/04/2024", "04/13/2024"], "date", day_first=False)
    assert out.to_list() == [dt.date(2024, 3, 4), dt.date(2024, 4, 13)]


def test_excel_serial_numbers_and_date_types():
    out, _ = conv([45382.0, 45382.5, 0.0, None], "datetime")
    assert out.to_list() == [dt.datetime(2024, 3, 31), dt.datetime(2024, 3, 31, 12), None, None]
    assert conv([45382.0], "date")[0].to_list() == [dt.date(2024, 3, 31)]
    d = pl.Series("d", [dt.date(2024, 1, 2)])
    o = te.TypeConvOptions()
    assert te.convert_series(d, "datetime", o)[0].to_list() == [dt.datetime(2024, 1, 2)]
    assert te.convert_series(d, "text", o)[0].to_list() == ["2024-01-02"]
    assert te.convert_series(d, "text", te.TypeConvOptions(date_format="%d/%m/%Y"))[0].to_list() == ["02/01/2024"]
    with pytest.raises(te.TypeConvConfigError, match="holds dates"):
        te.convert_series(d, "integer", o)
    with pytest.raises(te.TypeConvConfigError, match="yes/no"):
        te.convert_series(d, "boolean", o)


def test_boolean_and_text():
    out, _ = conv(["Yes", "NO", " y ", "1", "0", "maybe", "oui", "", None], "boolean", true_values=["oui"])
    assert out.to_list() == [True, False, True, True, False, None, True, None, None]
    assert conv([1, 0, 2], "boolean")[0].to_list() == [True, False, None]
    assert conv([True, False, None], "text")[0].to_list() == ["TRUE", "FALSE", None]
    assert conv([1.0, 2.5, 3], "text")[0].to_list() == ["1", "2.5", "3"]
    with pytest.raises(te.TypeConvConfigError, match="yes/no"):
        conv([True], "date")


def frame_opts(*pairs, **kw):
    return te.TypeConvOptions(conversions=[te.Conversion(c, to) for c, to in pairs], **kw)


def test_convert_frame_stats_and_problems():
    df = pl.DataFrame({"n": ["1", "x", "", "3"], "d": ["2024-01-05", "bad", None, "2024-02-01"], "keep": [1, 2, 3, 4]})
    res, stats, prob, changed, notes = te.convert_frame(df, frame_opts(("n", "integer"), ("D", "date")), 2)
    assert changed and res["n"].to_list() == [1, None, None, 3] and res["keep"].to_list() == [1, 2, 3, 4]
    s = {x["column"]: x for x in stats}
    assert (s["n"]["converted"], s["n"]["blank"], s["n"]["failed"], s["n"]["examples"]) == ("2", "1", "1", "x")
    assert s["d"]["from"] == "text" and s["d"]["to"] == "date"
    assert prob.to_dicts() == [{"Column": "n", "Row": 3, "Value": "x", "Reason": "not a whole number"},
                               {"Column": "d", "Row": 3, "Value": "bad", "Reason": "not a recognised date"}]


def test_unchanged_detection():
    df = pl.DataFrame({"t": ["a"], "i": [1]})
    _, _, _, changed, _ = te.convert_frame(df, frame_opts(("t", "text"), ("i", "integer")), 2)
    assert not changed
    _, _, _, changed, _ = te.convert_frame(df, frame_opts(("i", "decimal")), 2)
    assert changed


# ------------------------------------------------------------------ plan / execute
def make(tmp_path, df, name="t.xlsx", extra=None):
    p = tmp_path / name
    wr.write_workbook({"Data": df, **(extra or {})}, p, policy="overwrite")
    return p


def opts(tmp_path, *pairs, **kw):
    return te.TypeConvOptions(conversions=[te.Conversion(c, to) for c, to in pairs],
                              output_dir=str(tmp_path / "out"), **kw)


DF = pl.DataFrame({"id": ["1", "2", "3"], "amt": ["1,000.5", "x", "(5)"], "flag": ["yes", "no", "maybe"]})


def test_plan_problems_sheet_and_execute(tmp_path):
    src = make(tmp_path, DF, extra={"Other": pl.DataFrame({"q": [1]})})
    before = src.read_bytes()
    p = te.plan_conversion(src, opts(tmp_path, ("amt", "decimal"), ("flag", "boolean")))
    assert p.changed and p.can_run and not (tmp_path / "out").exists()
    assert p.detail.height == 2 and any("could not be converted" in w for w in p.warnings)
    assert any("Conversion problems" in w for w in p.warnings)
    res = te.execute_job(JobContext(), p)
    out = res.output_files[0]
    assert [s.name for s in rd.list_sheets(out)] == ["Data", "Conversion problems"]
    d = rd.read_table(out, "Data")
    assert d["amt"].to_list() == [1000.5, None, -5.0] and d["flag"].to_list() == [True, False, None]
    probs = rd.read_table(out, "Conversion problems")
    assert probs["Row"].to_list() == [3, 4] and probs["Column"].to_list() == ["amt", "flag"]
    assert src.read_bytes() == before


def test_no_problem_sheet_csv_and_other_sheets(tmp_path):
    src = make(tmp_path, DF, extra={"Other": pl.DataFrame({"q": [1]})})
    p = te.plan_conversion(src, opts(tmp_path, ("amt", "decimal"), problem_sheet=False, keep_other_sheets=True))
    out = te.execute_job(JobContext(), p).output_files[0]
    assert [s.name for s in rd.list_sheets(out)] == ["Data", "Other"]
    p = te.plan_conversion(src, opts(tmp_path, ("amt", "decimal"), output_format="csv"))
    assert te.execute_job(JobContext(), p).output_files[0].endswith(".csv")


def test_on_error_stop_blocks(tmp_path):
    src = make(tmp_path, DF)
    p = te.plan_conversion(src, opts(tmp_path, ("amt", "decimal"), on_error="stop"))
    assert p.blocked and not p.can_run
    with pytest.raises(te.t.TableOpError, match="could not be converted"):
        te.execute_job(JobContext(), p)
    ok = te.plan_conversion(src, opts(tmp_path, ("id", "integer"), on_error="stop"))
    assert ok.can_run and ok._result["id"].dtype == pl.Int64


def test_nothing_to_do_and_released_plan(tmp_path):
    src = make(tmp_path, pl.DataFrame({"t": ["a", "b"]}))
    p = te.plan_conversion(src, opts(tmp_path, ("t", "text")))
    assert not p.changed and not p.can_run and any("already have" in w for w in p.warnings)
    src = make(tmp_path, DF, "b.xlsx")
    p = te.plan_conversion(src, opts(tmp_path, ("amt", "decimal")))
    p.release()
    assert rd.read_table(te.execute_job(JobContext(), p).output_files[0], "Data")["amt"][0] == 1000.5


def test_validation(tmp_path):
    src = make(tmp_path, DF)
    for kw, msg in [({"conversions": []}, "at least one"), ({"on_error": "x"}, "blank or stop"),
                    ({"decimal_separator": ",,"}, "one character"), ({"thousands_separator": ".,"}, "one character"),
                    ({"thousands_separator": "."}, "must differ"), ({"date_format": "%Q%"}, "not valid")]:
        o = opts(tmp_path, ("amt", "decimal"))
        for k, v in kw.items():
            setattr(o, k, v)
        if kw.get("thousands_separator") == ".":
            o.decimal_separator = "."
        with pytest.raises(te.TypeConvConfigError, match=msg):
            te.plan_conversion(src, o)
    for pairs, msg in [([("amt", "weird")], "Unknown type"), ([("amt", "text"), ("AMT", "text")], "twice"),
                       ([("zzz", "text")], "not found")]:
        with pytest.raises(te.TableOpConfigError, match=msg):
            te.plan_conversion(src, opts(tmp_path, *pairs))
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        te.plan_conversion(src, opts(tmp_path, ("amt", "decimal")), ctx)


def test_large(tmp_path):
    n = 200_000
    df = pl.DataFrame({"n": [f"{i:,}" for i in range(n)], "d": ["31/03/2024"] * n})
    res, stats, prob, changed, _ = te.convert_frame(df, frame_opts(("n", "integer"), ("d", "date")), 2)
    assert prob.height == 0 and res["n"][1500] == 1500 and res["d"][0] == dt.date(2024, 3, 31)
