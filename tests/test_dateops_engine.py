import datetime as dt

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import dateops_engine as de
from core.job import JobContext

DF = pl.DataFrame({
    "d": ["2024-01-31", "31/03/2024", "garbage", None, "2024-02-29 14:30"],
    "e": ["2024-02-29", "2025-03-30", "2024-01-01", "2024-01-01", "2024-03-29 14:29"],
})


def S(op, **kw):
    return de.DateStep(op, **kw)


def run(*steps, df=DF, **kw):
    o = de.DateOpsOptions(steps=list(steps), today="2024-06-15", **kw)
    for i, s in enumerate(o.steps, 1):
        de.validate_step(s, i)
    return de.transform_frame(df, o, 2)


def test_reformat_in_place():
    out, stats, rows, _n, changed, bad = run(S("format", column="d", format="%d/%m/%Y"))
    assert changed and out["d"].to_list() == ["31/01/2024", "31/03/2024", None, None, "29/02/2024"]
    assert bad == 1 and stats[0]["problems"] == "1"
    note = [r for r in rows if r["Note"]]
    assert note == [{"Step": "1. Reformat", "Column": "d", "Row": 4, "Before": "garbage", "After": None, "Note": "not a date"}]


def test_extract_parts():
    df = pl.DataFrame({"x": ["2024-03-31 14:45", "2023-12-25"]})

    assert run(S("extract", column="x", part="year"), df=df)[0]["x year"].to_list() == [2024, 2023]
    for p, expected in [("month", [3, 12]), ("day", [31, 25]), ("weekday", [7, 1]), ("quarter", [1, 4]),
                        ("week", [13, 52]), ("day_of_year", [91, 359]), ("hour", [14, 0]), ("minute", [45, 0]),
                        ("month_name", ["March", "December"]), ("weekday_name", ["Sunday", "Monday"]),
                        ("year_month", ["2024-03", "2023-12"]), ("year_quarter", ["2024-Q1", "2023-Q4"])]:
        out = run(S("extract", column="x", part=p), df=df)[0]
        assert out.columns == ["x", f"x {de.PART_LABEL[p]}"], p
        assert out[:, 1].to_list() == expected, p


def test_add_dates_and_month_end():
    df = pl.DataFrame({"a": ["2024-01-31", "2024-03-31", None]})
    out = run(S("add", column="a", amount=1, unit="months"), df=df)[0]
    assert out["a"].dtype == pl.Date and out["a"].to_list() == [dt.date(2024, 2, 29), dt.date(2024, 4, 30), None]
    assert run(S("add", column="a", amount=-30, unit="days", target="b"), df=df)[0]["b"][0] == dt.date(2024, 1, 1)
    assert run(S("add", column="a", amount=2, unit="weeks"), df=df)[0]["a"][0] == dt.date(2024, 2, 14)
    assert run(S("add", column="a", amount=1, unit="years"), df=df)[0]["a"][0] == dt.date(2025, 1, 31)
    h = run(S("add", column="a", amount=5, unit="hours"), df=df)[0]["a"]
    assert h.dtype == pl.Datetime and h[0] == dt.datetime(2024, 1, 31, 5)


def test_difference_units():
    df = pl.DataFrame({"s": ["2024-01-31", "2024-01-31", "2024-03-15", "2024-01-01 10:00"],
                       "e": ["2024-02-29", "2024-03-30", "2024-01-15", "2024-01-02 12:30"]})
    def f(unit):
        return run(S("diff", column="s", column2="e", unit=unit), df=df)[0][:, 2].to_list()

    assert f("days") == [29, 59, -60, 1]
    assert f("weeks") == [4, 8, -8, 0]
    assert f("months") == [1, 1, -2, 0]            # 31 Jan -> 29 Feb counts as complete; negative when earlier
    assert f("years") == [0, 0, 0, 0]
    assert f("hours") == [696, 1416, -1440, 26]
    assert f("minutes")[3] == 26 * 60 + 30
    df2 = pl.DataFrame({"s": ["2020-02-29", "2024-06-16"], "e": ["2024-02-28", "2024-06-15"]})
    assert run(S("diff", column="s", column2="e", unit="years"), df=df2)[0][:, 2].to_list() == [3, 0]
    assert run(S("diff", column="s", column2="e", unit="months"), df=df2)[0][:, 2].to_list() == [47, 0]


def test_diff_to_today_and_names():
    out, stats, *_ = run(S("diff", column="d", use_today=True, unit="years"))
    assert out.columns == ["d", "Years from d to today", "e"] and out["Years from d to today"][0] == 0
    out = run(S("diff", column="d", column2="e", unit="days"))[0]
    assert out.columns == ["d", "e", "Days from d to e"]                # placed after the later of the two columns


def test_real_date_columns_and_serial_numbers():
    df = pl.DataFrame({"a": [dt.date(2024, 3, 31)], "n": [45382]})
    assert run(S("format", column="a", format="%d-%b-%Y"), df=df)[0]["a"][0] == "31-Mar-2024"
    assert run(S("format", column="n", format="%Y-%m-%d"), df=df)[0]["n"][0] == "2024-03-31"


def test_day_first_input_format_and_ambiguity():
    df = pl.DataFrame({"a": ["03/04/2024"]})
    *_, notes, _c, _b = run(S("extract", column="a", part="month"), df=df)
    assert run(S("extract", column="a", part="month"), df=df)[0]["a month"][0] == 4
    assert run(S("extract", column="a", part="month"), df=df, day_first=False)[0]["a month"][0] == 3
    assert any("day/month" in n for n in run(S("extract", column="a", part="month"), df=df)[3])
    assert run(S("extract", column="a", part="day"), df=df, input_format="%m/%d/%Y")[0]["a day"][0] == 4


def test_existing_target_replaced_and_unchanged_detected():
    df = pl.DataFrame({"a": ["2024-03-31"], "y": [1]})
    out, _s, _r, notes, ch, _b = run(S("extract", column="a", part="year", target="y"), df=df)
    assert out["y"][0] == 2024 and any("replaced" in n for n in notes) and ch
    df2 = pl.DataFrame({"a": ["2024-03-31"]})
    assert not run(S("format", column="a", format="%Y-%m-%d"), df=df2)[4]


def test_steps_chain():
    out = run(S("add", column="e", amount=1, unit="days", target="e2"),
              S("extract", column="e2", part="day", target="d2"))[0]
    assert out.columns == ["d", "e", "e2", "d2"] and out["d2"][0] == 1


def test_validation():
    for step, msg in [(S("nope", column="a"), "unknown"), (S("format"), "choose a date"),
                      (S("format", column="a", format="%Q"), "not valid"), (S("format", column="a", format=""), "not valid"),
                      (S("extract", column="a", part="x"), "part"), (S("add", column="a", unit="x", amount=1), "unit"),
                      (S("add", column="a", amount=0), "must not be 0"), (S("diff", column="a"), "second date")]:
        with pytest.raises(de.DateOpsConfigError, match=msg):
            de.validate_step(step, 1)
    with pytest.raises(de.DateOpsConfigError):
        de.validate_options(de.DateOpsOptions())
    with pytest.raises(de.DateOpsConfigError, match="Today"):
        de.validate_options(de.DateOpsOptions(steps=[S("format", column="a")], today="x"))
    o = de.DateOpsOptions(steps=[S("add", column="a", amount=2)])
    assert de.DateOpsOptions.from_dict(o.to_dict()).steps[0].amount == 2


@pytest.fixture
def xlsx(tmp_path):
    p = tmp_path / "t.xlsx"
    wr.write_workbook({"Data": DF, "Other": pl.DataFrame({"q": [1]})}, p, policy="overwrite")
    return p


def opts(tmp_path, *steps, **kw):
    return de.DateOpsOptions(steps=list(steps), output_dir=str(tmp_path / "out"), today="2024-06-15", **kw)


def test_plan_and_execute(xlsx, tmp_path):
    o = opts(tmp_path, S("extract", column="e", part="year"), S("diff", column="e", use_today=True, unit="days"))
    plan = de.plan_dateops(xlsx, o)
    assert plan.can_run and not (tmp_path / "out").exists() and plan.cols_out == 4
    res = de.execute_job(JobContext(), plan)
    out = rd.read_table(res.output_files[0], "Data")
    assert out["e year"].to_list() == [2024, 2025, 2024, 2024, 2024]
    assert out["Days from e to today"][0] == 107
    assert rd.read_table(xlsx, "Data").columns == ["d", "e"]


def test_bad_values_stop_and_blank(xlsx, tmp_path):
    plan = de.plan_dateops(xlsx, opts(tmp_path, S("extract", column="d", part="year"), on_error="stop"))
    assert plan.blocked and not plan.can_run
    plan = de.plan_dateops(xlsx, opts(tmp_path, S("extract", column="d", part="year")))
    assert plan.can_run and plan.detail.height == 1 and "1 problem" in plan.summary


def test_nothing_to_do_and_conflict(xlsx, tmp_path):
    iso = tmp_path / "iso.xlsx"
    wr.write_workbook({"Data": pl.DataFrame({"a": ["2024-03-31", "2024-04-01"]})}, iso, policy="overwrite")
    plan = de.plan_dateops(iso, opts(tmp_path, S("format", column="a", format="%Y-%m-%d")))
    assert not plan.can_run and any("Nothing would change" in w for w in plan.warnings)
    with pytest.raises(de.t.TableOpError):
        de.execute_job(JobContext(), plan)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "t_dates.xlsx").write_text("x")
    plan = de.plan_dateops(xlsx, opts(tmp_path, S("extract", column="e", part="year"), overwrite="error"))
    assert plan.conflict and not plan.can_run


def test_released_plan_rereads(xlsx, tmp_path):
    plan = de.plan_dateops(xlsx, opts(tmp_path, S("extract", column="e", part="month")))
    plan.release()
    res = de.execute_job(JobContext(), plan)
    assert rd.read_table(res.output_files[0], "Data")["e month"][0] == 2
    plan = de.plan_dateops(xlsx, opts(tmp_path, S("extract", column="e", part="day"), output_name="x"))
    plan.release()
    wr.write_workbook({"Data": DF.head(1)}, xlsx, policy="overwrite")
    with pytest.raises(de.t.TableOpError, match="changed"):
        de.execute_job(JobContext(), plan)


def test_missing_column():
    with pytest.raises(de.t.TableOpConfigError, match="not found"):
        run(S("format", column="zzz"))
