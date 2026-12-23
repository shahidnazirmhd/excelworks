import datetime as dt

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import formula_engine as fe
from core.job import JobContext

DF = pl.DataFrame({
    "price": ["10", "1,250.50", "x", None, "(5)"],
    "qty": [2, 3, 1, 4, 0],
    "name": ["Apple", "Banana pie", "apple", "", None],
    "score": [40, 60, 50, None, 90],
})


def S(op, **kw):
    return fe.FormulaStep(op, **kw)


def run(*steps, df=DF, **kw):
    o = fe.FormulaOptions(steps=list(steps), **kw)
    for i, s in enumerate(o.steps, 1):
        fe.validate_step(s, i)
    return fe.transform_frame(df, o, 2)


def calc(formula, df=DF):
    return run(S("expression", target="r", formula=formula), df=df)[0]["r"].to_list()


def test_arithmetic_and_text_numbers():
    assert calc("[qty] * 2 + 1") == [5, 7, 3, 9, 1]
    assert calc("[price] * [qty]") == [20, 3751.5, None, None, 0]
    assert calc("-[qty] ^ 2") == [-4, -9, -1, -16, 0]
    assert calc("2 ^ 3 ^ 2")[0] == 512                          # right associative
    assert calc("(1 + 2) * 3")[0] == 9
    assert calc("0.1 + 0.2")[0] == 0.3                          # float noise hidden


def test_division_by_zero_and_problems():
    out, stats, rows, _n, _c, bad = run(S("expression", target="r", formula="[score] / [qty]"))
    assert out["r"].to_list() == [20, 20, 50, None, None]
    notes = {(r["Row"], r["Note"][:8]) for r in rows}
    assert (6, "division") in notes and bad == 1 and stats[0]["problems"] == "1"
    out, stats, rows, _n, _c, bad = run(S("expression", target="r", formula="[price] + 1"))
    assert bad == 1 and any(r["Note"] == "not a number" and r["Before"] == "x" and r["Row"] == 4 for r in rows)


def test_functions():
    assert calc("ROUND([price] / 3, 1)")[:2] == [3.3, 416.8]
    assert calc("ROUND(2.5)")[0] == 3 and calc("ROUND(-2.5)")[0] == -3 and calc("ROUND(1.005, 2)")[0] == 1.01
    assert calc("ABS([price])")[4] == 5
    assert calc("SQRT([qty])")[:2] == [pytest.approx(1.4142135), pytest.approx(1.7320508)]
    assert calc("MOD([qty], 2)") == [0, 1, 1, 0, 0] and calc("MOD(-1, 3)")[0] == 2
    assert calc("SUM([qty], [score])") == [42, 63, 51, 4, 90]
    assert calc("AVERAGE([qty], [score])")[3] == 4 and calc("MAX([qty], [score])")[0] == 40
    assert calc("MIN([qty], [score])")[0] == 2
    assert calc("FLOOR(2.7) + CEILING(2.1)")[0] == 5
    assert calc('COALESCE([score], 0)')[3] == 0


def test_if_comparisons_text_and_logic():
    assert calc('IF([score] >= 50, "Pass", "Fail")') == ["Fail", "Pass", "Pass", "Fail", "Pass"]
    assert calc('IF([name] = "apple", 1, 0)') == [1, 0, 1, 0, 0]               # case-insensitive text equality
    assert calc('IF([name] = "", "blank", "x")') == ["x", "x", "x", "blank", "blank"]
    assert calc('IF([qty] > 1 AND NOT [score] < 50, "a", "b")') == ["b", "a", "b", "a", "b"]   # blank < 50 is false
    assert calc('IF([qty] > 1 AND [score] >= 50, "a", "b")') == ["b", "a", "b", "b", "b"]
    assert calc('IF([qty] = 0 OR [score] = 40, 1, 0)') == [1, 0, 0, 0, 1]
    assert calc('IF([score] <> 50, 1, 0)')[3] == 1                              # empty <> 50
    assert calc('IF(CONTAINS([name], "pie"), "y", "n")')[1] == "y"
    assert calc('IF(STARTSWITH([name], "app"), 1, 0)')[:3] == [1, 0, 1]
    assert calc('IF(ENDSWITH([name], "PIE"), 1, 0)')[1] == 1
    assert calc('IF(ISBLANK([score]), "none", "has")')[3] == "none"
    assert calc('[name] & "-" & [qty]')[:2] == ["Apple-2", "Banana pie-3"]
    assert calc('IF([qty] > 2, [score], "n/a")')[:3] == ["n/a", "60", "n/a"]       # mixed number/text -> text


def test_date_comparison_and_date_arithmetic_error():
    df = pl.DataFrame({"d": [dt.date(2024, 1, 1), dt.date(2025, 1, 1)]})
    assert calc('IF([d] > "2024-06-01", "late", "early")', df=df) == ["early", "late"]
    with pytest.raises(fe.FormulaConfigError, match="Date Transformation"):
        calc("[d] + 1", df=df)


def test_parse_errors():
    for text, msg in [("", "Enter a formula"), ("[a] +", "ends too early"), ("[a] ) 1", "Unexpected"),
                      ("foo + 1", "not understood"), ("NOPE(1)", "Unknown function"), ("ROUND()", "needs"),
                      ("1 $ 2", "Unexpected character"), ("IF([a] > 1, 2", "ends too early"),
                      ('IF("a", 1, 2)', None)]:
        if msg is None:
            with pytest.raises(fe.FormulaConfigError, match="condition"):
                calc(text)
            continue
        with pytest.raises(fe.FormulaConfigError, match=msg):
            fe.validate_step(S("expression", target="x", formula=text), 1)


def test_unknown_column():
    with pytest.raises(fe.t.TableOpConfigError, match="not found"):
        calc("[nope] + 1")


def test_condition_rules():
    out = run(S("condition", target="c", rules=[fe.Rule("name", "contains", "apple", "Fruit"),
                                                 fe.Rule("score", ">=", "60", "[score]"),
                                                 fe.Rule("score", "empty", "", "Missing")], else_value="Other"))[0]
    assert out["c"].to_list() == ["Fruit", "60", "Fruit", "Missing", "90"]
    out = run(S("condition", target="c", rules=[fe.Rule("qty", ">", "2", "1")], else_value="0"))[0]
    assert out["c"].to_list() == [0, 1, 0, 1, 0]
    out = run(S("condition", target="c", rules=[fe.Rule("name", "begins", "ban", "B"), fe.Rule("name", "not_empty", "", "N")]))[0]
    assert out["c"].to_list() == ["N", "B", "N", None, None]            # no else -> empty
    codes = pl.DataFrame({"code": ["007", "7"]})
    plain = run(S("condition", target="c", rules=[fe.Rule("code", "=", "7", "t")]), df=codes)[0]["c"].to_list()
    quoted = run(S("condition", target="c", rules=[fe.Rule("code", "=", '"7"', "t")]), df=codes)[0]["c"].to_list()
    assert plain == ["t", "t"] and quoted == [None, "t"]                  # a number compares as a number, "7" as text


def test_round_modes_and_in_place():
    df = pl.DataFrame({"v": [1234.567, -1.55, 2.5, None]})
    for mode, digits, expected in [("round", 1, [1234.6, -1.6, 2.5, None]), ("floor", 0, [1234, -2, 2, None]),
                                   ("ceiling", 0, [1235, -1, 3, None]), ("truncate", 1, [1234.5, -1.5, 2.5, None]),
                                   ("round", -2, [1200, 0, 0, None])]:
        out = run(S("round", column="v", mode=mode, digits=digits), df=df)[0]
        assert out.columns == ["v"] and out["v"].to_list() == expected, (mode, digits)
    assert not run(S("round", column="v", digits=15), df=df)[4]          # already at that precision
    out, _s, _r, notes, _c, _b = run(S("round", column="price", digits=0))
    assert out["price"].dtype == pl.Float64 or out["price"].dtype == pl.Int64
    assert out["price"].to_list() == [10, 1251, None, None, -5] and any("held text" in n for n in notes)


def test_percent_modes():
    df = pl.DataFrame({"a": [1, 3, 4], "b": [2, 0, 8]})
    assert run(S("percent", column="a", mode="of_total", digits=1), df=df)[0]["a %"].to_list() == [12.5, 37.5, 50]
    out, _s, rows, _n, _c, bad = run(S("percent", column="a", column2="b", mode="of_column", digits=0), df=df)
    assert out["a as % of b"].to_list() == [50, None, 50] and bad == 1
    out = run(S("percent", column="a", column2="b", mode="change", digits=-1), df=df)[0]
    assert out["% change a to b"].to_list() == [100, -100, 100]
    zero = run(S("percent", column="a", mode="of_total"), df=pl.DataFrame({"a": [0, 0]}))
    assert zero[0]["a %"].to_list() == [None, None] and zero[5] == 2


def test_running_modes_and_groups():
    df = pl.DataFrame({"v": [1.0, None, 3.0, 2.0, 5.0], "g": ["a", "a", "a", "b", "b"]})

    def r(mode, group=""):
        return run(S("running", column="v", mode=mode, group_by=group), df=df)[0][:, 1].to_list()

    assert r("sum") == [1, 1, 4, 6, 11]
    assert r("count") == [1, 1, 2, 3, 4]
    assert r("average") == [1, 1, 2, 2, 2.75]
    assert r("min") == [1, 1, 1, 1, 1] and r("max") == [1, 1, 3, 3, 5]
    assert r("sum", "g") == [1, 1, 4, 2, 7]
    lead = run(S("running", column="v", mode="sum"), df=pl.DataFrame({"v": [None, 2.0]}))[0][:, 1].to_list()
    assert lead == [None, 2]


def test_steps_chain_and_existing_target_replaced():
    out, _s, _r, notes, _c, _b = run(S("expression", target="t", formula="[qty] * 2"),
                                    S("expression", target="qty", formula="[t] + 1"))
    assert out["qty"].to_list() == [5, 7, 3, 9, 1] and any("replaced" in n for n in notes)
    assert out.columns == ["price", "qty", "t", "name", "score"]


def test_validation_and_roundtrip():
    for step, msg in [(S("nope"), "unknown"), (S("expression", formula="1"), "name for the new"),
                      (S("condition", target="x"), "at least one rule"),
                      (S("condition", target="x", rules=[fe.Rule("", "=", "1", "a")]), "choose a column"),
                      (S("condition", target="x", rules=[fe.Rule("a", "~", "1", "a")]), "unknown operator"),
                      (S("condition", target="x", rules=[fe.Rule("a", "=", "", "a")]), "enter the value"),
                      (S("round"), "choose a column"), (S("round", column="a", mode="zzz"), "mode"),
                      (S("round", column="a", digits=99), "digits"),
                      (S("percent", column="a", mode="of_column"), "second column"),
                      (S("running", column="a", mode="zzz"), "mode")]:
        with pytest.raises(fe.FormulaConfigError, match=msg):
            fe.validate_step(step, 1)
    with pytest.raises(fe.FormulaConfigError):
        fe.validate_options(fe.FormulaOptions())
    o = fe.FormulaOptions(steps=[S("condition", target="x", rules=[fe.Rule("a", "=", "1", "b")])])
    assert fe.FormulaOptions.from_dict(o.to_dict()).steps[0].rules[0].result == "b"


@pytest.fixture
def xlsx(tmp_path):
    p = tmp_path / "t.xlsx"
    wr.write_workbook({"Data": DF, "Other": pl.DataFrame({"q": [1]})}, p, policy="overwrite")
    return p


def opts(tmp_path, *steps, **kw):
    return fe.FormulaOptions(steps=list(steps), output_dir=str(tmp_path / "out"), **kw)


def test_plan_and_execute(xlsx, tmp_path):
    o = opts(tmp_path, S("expression", target="line", formula="[price] * [qty]"),
             S("running", column="qty", mode="sum"))
    plan = fe.plan_formulas(xlsx, o)
    assert plan.can_run and not (tmp_path / "out").exists() and plan.cols_out == 6
    assert plan.detail is not None and plan.stats[0]["problems"] == "1"
    res = fe.execute_job(JobContext(), plan)
    out = rd.read_table(res.output_files[0], "Data")
    assert out["line"].to_list()[:2] == [20, 3751.5] and out["qty running sum"].to_list() == [2, 5, 6, 10, 10]
    assert rd.read_table(xlsx, "Data").columns == ["price", "qty", "name", "score"]


def test_stop_on_problems_and_blank(xlsx, tmp_path):
    plan = fe.plan_formulas(xlsx, opts(tmp_path, S("expression", target="r", formula="[price] + 1"), on_error="stop"))
    assert plan.blocked and not plan.can_run
    plan = fe.plan_formulas(xlsx, opts(tmp_path, S("expression", target="r", formula="[price] + 1")))
    assert plan.can_run and "1 problem" in plan.summary


def test_nothing_to_do_conflict_and_release(xlsx, tmp_path):
    iso = tmp_path / "n.xlsx"
    wr.write_workbook({"Data": pl.DataFrame({"a": [1.5, 2.25]})}, iso, policy="overwrite")
    plan = fe.plan_formulas(iso, opts(tmp_path, S("round", column="a", digits=2)))
    assert not plan.can_run and any("Nothing would change" in w for w in plan.warnings)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "t_calculated.xlsx").write_text("x")
    plan = fe.plan_formulas(xlsx, opts(tmp_path, S("expression", target="r", formula="1"), overwrite="error"))
    assert plan.conflict and not plan.can_run
    plan = fe.plan_formulas(xlsx, opts(tmp_path, S("expression", target="r", formula="[qty]+1"), output_name="rel"))
    plan.release()
    res = fe.execute_job(JobContext(), plan)
    assert rd.read_table(res.output_files[0], "Data")["r"].to_list() == [3, 4, 2, 5, 1]
    plan = fe.plan_formulas(xlsx, opts(tmp_path, S("expression", target="r", formula="[qty]+2"), output_name="rel2"))
    plan.release()
    wr.write_workbook({"Data": DF.head(1)}, xlsx, policy="overwrite")
    with pytest.raises(fe.t.TableOpError, match="changed"):
        fe.execute_job(JobContext(), plan)
