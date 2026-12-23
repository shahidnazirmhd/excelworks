import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import textops_engine as te
from core.job import JobContext

DF = pl.DataFrame({
    "name": ["  mcDONALD's  farm ", "ann-marie smith", None, "BOB"],
    "code": ["7", "42", "123", "5"],
    "mail": ["x a@b.com y", "none", "c.d@e.org", None],
    "full": ["Smith, John", "Doe, Jane A", "Solo", "a, b, c"],
})


def run(*steps, df=DF):
    o = te.TextOpsOptions(steps=list(steps))
    for i, s in enumerate(o.steps, 1):
        te.validate_step(s, i)
    return te.transform_frame(df, o, 2)


def S(op, **kw):
    return te.TextStep(op, **kw)


def test_trim_and_case():
    out, stats, changes, _n, changed = run(S("trim", column="name", mode="all"), S("case", column="name", mode="title"))
    assert changed and out["name"].to_list() == ["Mcdonald's Farm", "Ann-Marie Smith", None, "Bob"]
    assert stats[0]["changed"] == "1" and stats[1]["changed"] == "3"
    assert {"Step", "Column", "Row", "Before", "After"} == set(pl.DataFrame(changes).columns)
    assert changes[0]["Row"] == 2                       # Excel row of the first data row


def test_sentence_lower_upper():
    out = run(S("case", column="name", mode="sentence", target="s"), S("case", column="code", mode="lower"))[0]
    assert out["s"][3] == "Bob" and out.columns.index("s") == 1
    assert out["code"].to_list() == ["7", "42", "123", "5"]       # unchanged -> still untouched


def test_replace_literal_regex_case():
    out = run(S("replace", column="full", text="smith", text2="$1"))[0]
    assert out["full"][0] == "$1, John"                            # literal, case-insensitive by default
    out = run(S("replace", column="full", text="smith", text2="X", case_sensitive=True))[0]
    assert out["full"][0] == "Smith, John"
    out = run(S("replace", column="full", text=r"(\w+), (\w+)", text2="$2 $1", regex=True))[0]
    assert out["full"][0] == "John Smith"


def test_remove_modes():
    df = pl.DataFrame({"a": ["a1-b2 c3!", "x"]})
    assert run(S("remove", column="a", mode="digits"), df=df)[0]["a"][0] == "a-b c!"
    assert run(S("remove", column="a", mode="letters"), df=df)[0]["a"][0] == "1-2 3!"
    assert run(S("remove", column="a", mode="punctuation"), df=df)[0]["a"][0] == "a1b2 c3"
    assert run(S("remove", column="a", mode="spaces"), df=df)[0]["a"][0] == "a1-b2c3!"
    assert run(S("remove", column="a", mode="chars", text="-!]"), df=df)[0]["a"][0] == "a1b2 c3"


def test_pad_numbers_and_text():
    df = pl.DataFrame({"n": [7, 42, 12345], "t": ["ab", "abcdef", None]})
    out, stats, *_ = run(S("pad", column="n", number=4, text="0"), S("pad", column="t", mode="right", number=4, text="."), df=df)
    assert out["n"].to_list() == ["0007", "0042", "12345"] and out["t"].to_list() == ["ab..", "abcdef", None]


def test_numeric_column_stays_numeric_if_nothing_changes():
    df = pl.DataFrame({"n": [1, 2]})
    out, _s, _c, _n, changed = run(S("trim", column="n"), df=df)
    assert not changed and out["n"].dtype == pl.Int64


def test_extract_modes():
    assert run(S("extract", column="mail", mode="email", target="e"))[0]["e"].to_list() == ["a@b.com", None, "c.d@e.org", None]
    assert run(S("extract", column="full", mode="first", number=3, target="f"))[0]["f"][0] == "Smi"
    assert run(S("extract", column="full", mode="last", number=2, target="f"))[0]["f"][1] == " A"
    assert run(S("extract", column="full", mode="before", text=",", target="f"))[0]["f"].to_list() == ["Smith", "Doe", None, "a"]
    assert run(S("extract", column="full", mode="after", text=", ", from_end=True, target="f"))[0]["f"].to_list() == ["John", "Jane A", None, "c"]
    assert run(S("extract", column="full", mode="before", text=",", if_missing="keep", target="f"))[0]["f"][2] == "Solo"
    df = pl.DataFrame({"a": ["id[123]x", "none"]})
    assert run(S("extract", column="a", mode="between", text="[", text2="]", target="b"), df=df)[0]["b"].to_list() == ["123", None]
    assert run(S("extract", column="a", mode="regex", text=r"id\[(\d+)\]", target="b"), df=df)[0]["b"].to_list() == ["123", None]
    assert run(S("extract", column="a", mode="regex", text=r"[a-z]+", target="b"), df=df)[0]["b"].to_list() == ["id", "none"]
    assert run(S("extract", column="a", mode="digits", target="b"), df=df)[0]["b"].to_list() == ["123", None]
    assert run(S("extract", column="a", mode="letters", target="b"), df=df)[0]["b"].to_list() == ["idx", "none"]


def test_split_variants():
    out = run(S("split", column="full", text=",", number=2, names=["Last", "First"], keep_original=False))[0]
    assert out.columns == ["name", "code", "mail", "Last", "First"]
    assert out["First"].to_list() == ["John", "Jane A", None, "b, c"]
    out = run(S("split", column="full", text=","))[0]                 # automatic: 3 parts, original kept
    assert out.columns[3:7] == ["full", "full 1", "full 2", "full 3"] and out["full 3"].to_list() == [None, None, None, "c"]


def test_split_limits():
    df = pl.DataFrame({"a": [",".join(["x"] * 150)]})
    with pytest.raises(te.TextOpsConfigError, match="at most 100"):
        run(S("split", column="a", text=","), df=df)


def test_merge():
    df = pl.DataFrame({"a": ["x", None, "", "z"], "b": ["1", "2", "", None], "c": ["p", "q", "r", "s"]})
    out = run(S("merge", columns=["a", "b"], text="-", target="m"), df=df)[0]
    assert out["m"].to_list() == ["x-1", "2", None, "z"] and out.columns == ["a", "b", "m", "c"]
    out = run(S("merge", columns=["a", "b"], text="-", target="m", skip_empty=False, keep_original=False), df=df)[0]
    assert out["m"].to_list() == ["x-1", "-2", "-", "z-"] and out.columns == ["m", "c"]


def test_steps_see_earlier_results_and_existing_target_is_replaced():
    out, _s, _c, notes, _ch = run(S("split", column="full", text=",", number=2, names=["L", "F"]),
                                  S("case", column="L", mode="upper", target="code"))
    assert out["code"][0] == "SMITH" and any("replaced" in n for n in notes)


def test_validation_errors():
    for step, msg in [(S("nope", column="a"), "unknown"), (S("replace", column="a"), "find"),
                      (S("replace", column="a", text="(", regex=True), "valid pattern"),
                      (S("pad", column="a", number=3, text="ab"), "one character"),
                      (S("pad", column="a", number=0, text="0"), "width"),
                      (S("extract", column="a", mode="first"), "how many"),
                      (S("split", column="a"), "delimiter"),
                      (S("merge", columns=["a"], target="x"), "two columns"),
                      (S("merge", columns=["a", "b"]), "name for the merged"),
                      (S("trim"), "choose a column"),
                      (S("case", column="a", mode="weird"), "mode"),
                      (S("split", column="a", text=",", number=3, names=["x", "y"]), r"name\(s\) given")]:
        with pytest.raises(te.TextOpsConfigError, match=msg):
            te.validate_step(step, 1)
    with pytest.raises(te.TextOpsConfigError):
        te.validate_options(te.TextOpsOptions())


def test_missing_column_message():
    with pytest.raises(te.TableOpConfigError, match="not found"):
        run(S("trim", column="zzz"))


def test_title_case_apostrophe_and_options_roundtrip():
    o = te.TextOpsOptions(steps=[S("merge", columns=["a", "b"], target="m")])
    assert te.TextOpsOptions.from_dict(o.to_dict()).steps[0].columns == ["a", "b"]
    assert te._title("don't STOP o'neil") == "Don't Stop O'neil"


@pytest.fixture
def xlsx(tmp_path):
    p = tmp_path / "t.xlsx"
    wr.write_workbook({"Data": DF, "Other": pl.DataFrame({"q": [1]})}, p, policy="overwrite")
    return p


def opts(tmp_path, *steps, **kw):
    return te.TextOpsOptions(steps=list(steps), output_dir=str(tmp_path / "out"), **kw)


def test_plan_writes_nothing_and_execute_creates_file(xlsx, tmp_path):
    o = opts(tmp_path, S("trim", column="name", mode="all"), S("pad", column="code", number=4, text="0"))
    plan = te.plan_textops(xlsx, o)
    assert plan.can_run and not (tmp_path / "out").exists()
    assert plan.detail.height >= 5 and plan.rows_out == 4
    res = te.execute_job(JobContext(), plan)
    out = rd.read_table(res.output_files[0], "Data")
    assert out["code"].to_list() == ["0007", "0042", "0123", "0005"]
    assert out["name"][0] == "mcDONALD's farm"
    assert rd.read_table(xlsx, "Data")["code"].to_list() == ["7", "42", "123", "5"]      # source untouched


def test_nothing_to_do_disables_run(xlsx, tmp_path):
    plan = te.plan_textops(xlsx, opts(tmp_path, S("case", column="code", mode="upper")))
    assert not plan.can_run and any("Nothing would change" in w for w in plan.warnings)
    with pytest.raises(te.t.TableOpError):
        te.execute_job(JobContext(), plan)


def test_released_plan_rereads_and_detects_changed_source(xlsx, tmp_path):
    plan = te.plan_textops(xlsx, opts(tmp_path, S("case", column="full", mode="upper")))
    plan.release()
    res = te.execute_job(JobContext(), plan)
    assert rd.read_table(res.output_files[0], "Data")["full"][0] == "SMITH, JOHN"
    plan = te.plan_textops(xlsx, opts(tmp_path, S("case", column="full", mode="lower"), output_name="again"))
    plan.release()
    wr.write_workbook({"Data": DF.head(2)}, xlsx, policy="overwrite")
    with pytest.raises(te.t.TableOpError, match="changed"):
        te.execute_job(JobContext(), plan)


def test_csv_output_and_overwrite_error(xlsx, tmp_path):
    o = opts(tmp_path, S("case", column="full", mode="upper"), output_format="csv", overwrite="error")
    r = te.run_textops(JobContext(), xlsx, o)
    assert r.output_files[0].endswith(".csv")
    plan = te.plan_textops(xlsx, o)
    assert plan.conflict and not plan.can_run


def test_keep_other_sheets(xlsx, tmp_path):
    o = opts(tmp_path, S("case", column="full", mode="upper"), keep_other_sheets=True)
    r = te.run_textops(JobContext(), xlsx, o)
    assert [s.name for s in rd.list_sheets(r.output_files[0])] == ["Data", "Other"]
