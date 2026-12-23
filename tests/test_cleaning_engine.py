import polars as pl
import pytest

from core import cleaning_engine as ce
from core import excel_reader as rd
from core import excel_writer as wr
from core.job import JobContext, OperationCancelled


def make(tmp_path, df, name="c.xlsx", extra=None):
    p = tmp_path / name
    wr.write_workbook({"Data": df, **(extra or {})}, p, policy="overwrite")
    return p


def opts(tmp_path, **kw):
    return ce.CleaningOptions(output_dir=str(tmp_path / "out"), **kw)


def clean(tmp_path, df, **kw):
    return ce.plan_cleaning(make(tmp_path, df), opts(tmp_path, **kw))


def step(plan, label):
    return next(s for s in plan.stats if s["step"].startswith(label))


DF = pl.DataFrame({"name": ["  Ann  Lee ", "BOB", "n/a", "carol x", "-"], "n": [1, 2, 3, 4, 5],
                   "note": ["a​b", "x", "  ", "y", "z"]})


def test_text_steps_and_counts(tmp_path):
    p = clean(tmp_path, DF)
    r = p._result
    assert r["name"].to_list() == ["Ann Lee", "BOB", "n/a", "carol x", "-"]
    assert r["note"].to_list() == ["ab", "x", None, "y", "z"] and r["n"].to_list() == [1, 2, 3, 4, 5]
    assert step(p, "Remove invisible")["cells"] == "2" and step(p, "Trim")["cells"] == "2"   # Ann, whitespace note
    assert step(p, "Collapse")["cells"] == "1" and p.changed and p.can_run


def test_case_tokens_punctuation(tmp_path):
    df = pl.DataFrame({"t": ["hello WORLD", "“quote” – it’s…", "N/A", "none"]})
    p = clean(tmp_path, df, case="title", normalize_punctuation=True, null_tokens=["n/a", "None"],
              remove_blank_rows=False)
    assert p._result["t"].to_list() == ['Hello World', '"Quote" - It\'S...', None, None]
    p = clean(tmp_path, df, case="upper")
    assert p._result["t"][0] == "HELLO WORLD"
    p = clean(tmp_path, df, case="lower", blank_to_null=False)
    assert p._result["t"][2] == "n/a"


def test_column_scope_and_find(tmp_path):
    df = pl.DataFrame({"a": [" x "], "b": [" y "], "n": [1]})
    p = clean(tmp_path, df, columns=["A"])
    assert p._result["a"].to_list() == ["x"] and p._result["b"].to_list() == [" y "]
    with pytest.raises(ce.CleaningConfigError, match="at least one"):
        clean(tmp_path, df, columns=[])
    with pytest.raises(ce.TableOpConfigError, match="not found"):
        clean(tmp_path, df, columns=["zz"])


def test_headers():
    df = pl.DataFrame({" First   Name ": [1], "First Name": [2], "Third  ": [3], "   ": [4]})
    r, stats, changed = ce.clean_frame(df, ce.CleaningOptions(clean_headers=True, remove_blank_rows=False))
    assert r.columns == ["First Name", "First Name_2", "Third", "Column"] and changed
    assert stats[0]["cells"] == "4 name(s)"
    r, stats, changed = ce.clean_frame(pl.DataFrame({"a": [1]}), ce.CleaningOptions(clean_headers=True))
    assert not changed


def test_fill_down_blank_rows_and_columns(tmp_path):
    df = pl.DataFrame({"g": ["a", None, "b", None, None], "v": [1, None, 2, None, None], "e": [None] * 5,
                       "s": ["x", "y", None, "z", "w"]})
    p = clean(tmp_path, df, columns=["g", "v"], fill_down=True, remove_blank_rows=True, remove_blank_columns=True)
    assert p._result["g"].to_list() == ["a", "a", "b", "b", "b"] and p._result["v"].to_list() == [1, 1, 2, 2, 2]
    assert p._result.columns == ["g", "v", "s"] and p._result.height == 5   # fill made rows non-blank
    p = clean(tmp_path, df.with_columns(pl.lit(None, dtype=pl.String).alias("e2")), remove_blank_rows=True,
              remove_blank_columns=True)
    assert "e" not in p._result.columns and "e2" not in p._result.columns and p.cols_out == 3
    blank = pl.DataFrame({"a": ["x", None, "y"], "b": ["q", " ", "w"]})
    p = clean(tmp_path, blank)
    assert p.rows_out == 2 and step(p, "Remove blank rows")["cells"] == "1 row(s)"


def test_everything_blank_columns_error(tmp_path):
    df = pl.DataFrame({"a": ["x", None], "b": [None, None]})
    with pytest.raises(ce.CleaningConfigError):
        ce.clean_frame(pl.DataFrame({"a": [None, None]}, schema={"a": pl.String}),
                       ce.CleaningOptions(remove_blank_rows=False, remove_blank_columns=True))
    assert clean(tmp_path, df, remove_blank_columns=True)._result.columns == ["a"]


def test_clean_data_blocks_export(tmp_path):
    p = clean(tmp_path, pl.DataFrame({"a": ["x", "y"], "n": [1, 2]}))
    assert not p.changed and not p.can_run and any("already clean" in w for w in p.warnings)
    p = clean(tmp_path, pl.DataFrame({"n": [1, 2]}))
    assert any("no text columns" in w for w in p.warnings)


def test_execute_source_untouched_other_sheets(tmp_path):
    src = make(tmp_path, DF, extra={"Other": pl.DataFrame({"q": [" 1 "]})})
    before = src.read_bytes()
    p = ce.plan_cleaning(src, opts(tmp_path, keep_other_sheets=True))
    assert not (tmp_path / "out").exists()
    res = ce.execute_job(JobContext(), p)
    out = res.output_files[0]
    assert rd.read_table(out, "Data")["name"][0] == "Ann Lee" and rd.read_table(out, "Other")["q"][0] == " 1 "
    assert src.read_bytes() == before
    p = ce.plan_cleaning(src, opts(tmp_path))
    p.release()
    assert rd.read_table(ce.execute_job(JobContext(), p).output_files[0]).height == 5


def test_csv_output_validation_cancel(tmp_path):
    src = make(tmp_path, DF)
    res = ce.run_cleaning(JobContext(), src, opts(tmp_path, output_format="csv"))
    assert res.output_files[0].endswith(".csv")
    with pytest.raises(ce.CleaningConfigError, match="Case"):
        ce.plan_cleaning(src, opts(tmp_path, case="weird"))
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        ce.plan_cleaning(src, opts(tmp_path), ctx)


def test_large(tmp_path):
    n = 200_000
    df = pl.DataFrame({"t": [f"  v{i}  " if i % 2 else f"v{i}" for i in range(n)]})
    r, stats, changed = ce.clean_frame(df, ce.CleaningOptions())
    assert changed and r["t"][1] == "v1" and r.height == n
