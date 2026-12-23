import gc
import zipfile
from pathlib import Path

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import import_export_engine as ie
from core.job import JobContext, OperationCancelled


def opts(tmp_path, **kw):
    kw.setdefault("output_dir", str(tmp_path / "out"))
    return ie.ConvertOptions(**kw)


@pytest.fixture
def book(tmp_path):
    p = tmp_path / "book.xlsx"
    wr.write_workbook({"Sales": pl.DataFrame({"id": ["00123", "7"], "amt": [1.5, 2.0]}),
                       "Other": pl.DataFrame({"k": ["a", "b", "c"]})}, p, policy="overwrite")
    return p


def run(files, o):
    plan = ie.plan_convert(files, o)
    return plan, ie.execute_job(JobContext(), plan)


def test_reader_overrides_encoding_and_delimiter(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("a|b\n1|é\n", encoding="cp1252")
    df = rd.read_table(p, encoding="cp1252", delimiter="|")
    assert df.columns == ["a", "b"] and df["b"][0] == "é"
    assert rd.read_table(p).columns == ["a", "b"]                   # automatic detection still works


def test_xlsx_to_csv_first_sheet_keeps_text(tmp_path, book):
    plan, res = run([book], opts(tmp_path, output_format="csv"))
    assert [i.sheets for i in plan.items] == [["Sales"]] and res.records == 2
    out = Path(res.output_files[0])
    assert out.name == "book.csv" and out.read_text(encoding="utf-8-sig").splitlines() == ["id,amt", "00123,1.5", "7,2.0"]
    assert rd.read_table(book, "Sales").height == 2                  # original untouched


def test_all_sheets_text_makes_one_file_per_sheet_and_xlsx_keeps_one_workbook(tmp_path, book):
    _, res = run([book], opts(tmp_path, output_format="tsv", sheet_mode="all"))
    assert sorted(Path(f).name for f in res.output_files) == ["book_Other.tsv", "book_Sales.tsv"]
    _, res = run([book], opts(tmp_path, output_format="xlsx", sheet_mode="all", output_dir=str(tmp_path / "x")))
    assert [s.name for s in rd.list_sheets(res.output_files[0])] == ["Sales", "Other"]
    assert rd.read_table(res.output_files[0], "Other").height == 3


def test_named_sheet_and_missing_sheet(tmp_path, book):
    _, res = run([book], opts(tmp_path, sheet_mode="named", sheet="other"))
    assert Path(res.output_files[0]).read_text(encoding="utf-8-sig").startswith("k")
    with pytest.raises(ie.ConvertConfigError, match="not found"):
        ie.plan_convert([book], opts(tmp_path, sheet_mode="named", sheet="Nope"))
    with pytest.raises(ie.ConvertConfigError, match="name of the worksheet"):
        ie.plan_convert([book], opts(tmp_path, sheet_mode="named"))


def test_text_encoding_delimiter_roundtrip(tmp_path):
    src = tmp_path / "semi.txt"
    src.write_text("code;name\n007;Zoë\n8;Ünal\n", encoding="cp1252")
    _, res = run([src], opts(tmp_path, input_encoding="cp1252", input_delimiter=";", keep_text=True,
                             output_encoding="utf-8", output_delimiter="|"))
    assert Path(res.output_files[0]).read_text(encoding="utf-8").splitlines() == ["code|name", "007|Zoë", "8|Ünal"]


def test_keep_text_and_no_header(tmp_path):
    src = tmp_path / "n.csv"
    src.write_text("1,2\n3,4\n")
    _, res = run([src], opts(tmp_path, output_format="xlsx", has_header=False))
    df = rd.read_table(res.output_files[0], has_header=False)
    assert df.height == 2 and df.width == 2
    _, res = run([src], opts(tmp_path, output_format="csv", has_header=False, output_dir=str(tmp_path / "o2")))
    assert Path(res.output_files[0]).read_text(encoding="utf-8-sig").splitlines() == ["1,2", "3,4"]


def test_zip_members_and_duplicate_names_and_bad_files(tmp_path):
    z = tmp_path / "pack.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("a.csv", "x,y\n1,2\n")
        zf.writestr("sub/b.csv", "x,y\n3,4\n")
    d1, d2 = tmp_path / "d1", tmp_path / "d2"
    d1.mkdir(), d2.mkdir()
    (d1 / "same.csv").write_text("q\n1\n")
    (d2 / "same.csv").write_text("q\n2\n")
    broken = tmp_path / "broken.xlsx"
    broken.write_bytes(b"not a workbook")
    plan = ie.plan_convert([z, d1 / "same.csv", d2 / "same.csv", broken, tmp_path / "missing.csv", tmp_path / "x.pdf"],
                           opts(tmp_path, output_format="xlsx"))
    status = {i.display: i.status for i in plan.items}
    assert status["pack/a.csv"] == "Ready" and status["broken.xlsx"] == "Problem" and status["missing.csv"] == "Problem"
    assert status["x.pdf"] == "Problem"
    names = sorted(p.name for i in plan.ready for p in i.outputs)
    assert len(names) == len(set(names)) == 4                           # a, b, same, same (2)
    workdir = plan.workdir
    res = ie.execute_job(JobContext(), plan)
    assert res.data.converted == 4 and res.data.failed == 3 and "3 failed" in res.summary
    assert not workdir.exists()                                         # temporary folder removed


def test_plan_cleans_temp_folder_when_dropped(tmp_path):
    plan = ie.plan_convert([_csv(tmp_path)], opts(tmp_path))
    wd = plan.workdir
    assert wd.exists()
    del plan
    gc.collect()
    assert not wd.exists()


def _csv(tmp_path, name="a.csv"):
    p = tmp_path / name
    p.write_text("x\n1\n")
    return p


def test_overwrite_policies(tmp_path):
    src = _csv(tmp_path)
    o = opts(tmp_path, output_format="tsv")
    _, first = run([src], o)
    _, second = run([src], o)                                           # rename
    assert Path(second.output_files[0]).name == "a_1.tsv"
    _, third = run([src], opts(tmp_path, output_format="tsv", overwrite="overwrite"))
    assert Path(third.output_files[0]).name == "a.tsv"
    plan = ie.plan_convert([src], opts(tmp_path, output_format="tsv", overwrite="error"))
    assert plan.conflict and not plan.can_run and any("already exist" in w for w in plan.warnings)
    with pytest.raises(ie.ConvertError, match="already exist"):
        ie.execute_job(JobContext(), plan)


def test_never_overwrites_the_source(tmp_path):
    src = _csv(tmp_path)
    _, res = run([src], ie.ConvertOptions(output_format="csv", output_dir=str(tmp_path), overwrite="overwrite"))
    assert Path(res.output_files[0]).name == "a_1.csv" and src.read_text() == "x\n1\n"


def test_stop_on_error_and_all_failed(tmp_path):
    good, bad = _csv(tmp_path), tmp_path / "bad.xlsx"
    bad.write_bytes(b"junk")
    plan = ie.plan_convert([good, bad], opts(tmp_path))
    assert plan.summary.startswith("1 of 2")
    res = ie.execute_job(JobContext(), plan)
    assert [f.status for f in res.data.files] == ["Converted", "Failed"]
    only_bad = ie.plan_convert([bad], opts(tmp_path, output_dir=str(tmp_path / "z")))
    assert not only_bad.can_run
    with pytest.raises(ie.ConvertError, match="There is no file"):
        ie.execute_job(JobContext(), only_bad)


def test_failure_during_write_is_reported_and_stop_mode(tmp_path):
    a = _csv(tmp_path, "a.csv")
    b = tmp_path / "b.csv"
    b.write_text("x\n1\n")
    c = _csv(tmp_path, "c.csv")
    plan = ie.plan_convert([a, b, c], opts(tmp_path, on_error="stop"))
    b.write_text("")                                                    # changed after the plan
    with pytest.raises(ie.ConvertError, match="changed after the plan"):
        ie.execute_job(JobContext(), plan)
    b.write_text("x\n1\n")
    plan = ie.plan_convert([a, b, c], opts(tmp_path, on_error="stop", output_dir=str(tmp_path / "o2")))
    plan.items[1].sheets = ["x"]
    b.write_bytes(b"")                                                  # same stat? force empty-sheet read error
    plan.fingerprints = {}
    res = ie.execute_job(JobContext(), plan)
    assert [f.status for f in res.data.files] == ["Converted", "Failed"]   # stopped before c


def test_cancel_leaves_no_partial_file(tmp_path):
    src = _csv(tmp_path)
    plan = ie.plan_convert([src], opts(tmp_path))
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        ie.execute_job(ctx, plan)
    assert not list((tmp_path / "out").glob("*")) if (tmp_path / "out").exists() else True


def test_option_validation(tmp_path):
    for kw, msg in [(dict(output_format="pdf"), "Unknown output format"), (dict(overwrite="x"), "overwrite option"),
                    (dict(sheet_mode="x"), "Worksheets must"), (dict(input_encoding="zz"), "input encoding"),
                    (dict(output_encoding="zz"), "output encoding"), (dict(input_delimiter="x"), "input delimiter"),
                    (dict(output_delimiter="x"), "output delimiter"), (dict(on_error="x"), "On a problem"),
                    (dict(output_dir=""), "output folder")]:
        with pytest.raises(ie.ConvertConfigError, match=msg):
            ie.validate_options(ie.ConvertOptions(**{"output_dir": "x", **kw}))
    with pytest.raises(ie.ConvertConfigError, match="at least one"):
        ie.plan_convert([], opts(tmp_path))
    f = tmp_path / "file"
    f.write_text("x")
    with pytest.raises(ie.ConvertConfigError, match="is a file"):
        ie.plan_convert([_csv(tmp_path)], ie.ConvertOptions(output_dir=str(f)))
    o = ie.ConvertOptions.from_dict({**ie.ConvertOptions().to_dict(), "bogus": 1})
    assert o == ie.ConvertOptions()


def test_unencodable_characters_warn(tmp_path):
    src = tmp_path / "u.csv"
    src.write_text("t\n中文\n", encoding="utf-8")
    _, res = run([src], opts(tmp_path, output_encoding="cp1252"))
    assert any("cannot be represented" in w for w in res.data.warnings)
