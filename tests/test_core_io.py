import datetime as dt
import shutil
import subprocess
import zipfile
from pathlib import Path

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import file_manager as fm
from core.job import JobContext, OperationCancelled


# ----------------------------------------------------------------------------- helpers
def make_xlsx(path: Path, sheets: dict[str, pl.DataFrame]) -> Path:
    return wr.write_workbook(sheets, path, policy="overwrite").path


def write_text(path: Path, text: str, encoding="utf-8") -> Path:
    path.write_bytes(text.encode(encoding))
    return path


def leftovers(folder: Path) -> list[str]:
    """Names left in the output folder, ignoring the app-data dir; also proves the app temp dir is clean."""
    from app.config import temp_dir
    assert list(temp_dir().iterdir()) == [], "XlsxWriter temporary files were not cleaned up"
    return sorted(p.name for p in folder.iterdir() if p.name != "appdata")


# ----------------------------------------------------------------------------- file_manager
def test_sanitize_filename():
    assert fm.sanitize_filename('a<b>:c"/d\\e|f?g*') == "a_b__c__d_e_f_g_"
    assert fm.sanitize_filename("CON") == "_CON"
    assert fm.sanitize_filename("  ...  ") == "output"
    assert fm.sanitize_filename("name. ") == "name"
    assert len(fm.sanitize_filename("x" * 400)) <= 150


def test_resolve_output_path_policies(tmp_path):
    target = tmp_path / "out.xlsx"
    assert fm.resolve_output_path(target) == target
    target.write_text("x")
    assert fm.resolve_output_path(target, "rename") == tmp_path / "out_1.xlsx"
    (tmp_path / "out_1.xlsx").write_text("x")
    assert fm.resolve_output_path(target, "rename") == tmp_path / "out_2.xlsx"
    assert fm.resolve_output_path(target, "overwrite") == target
    with pytest.raises(FileExistsError):
        fm.resolve_output_path(target, "error")


def test_inputs_are_never_overwritten(tmp_path):
    src = tmp_path / "in.xlsx"
    src.write_text("x")
    assert fm.resolve_output_path(src, "overwrite", protected=[src]) == tmp_path / "in_1.xlsx"


def test_atomic_target_keeps_old_file_on_failure(tmp_path):
    final = tmp_path / "a.txt"
    final.write_text("old")
    with pytest.raises(RuntimeError):
        with fm.atomic_target(final) as tmp:
            tmp.write_text("partial")
            raise RuntimeError("boom")
    assert final.read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["a.txt"]
    with fm.atomic_target(final) as tmp:
        tmp.write_text("new")
    assert final.read_text() == "new"


def test_ensure_output_dir(tmp_path):
    folder = fm.ensure_output_dir(tmp_path / "a" / "b")
    assert folder.is_dir() and list(folder.iterdir()) == []
    with pytest.raises(fm.FileSafetyError):
        fm.ensure_output_dir("   ")


def test_extract_zip_is_safe(tmp_path):
    z = tmp_path / "in.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../../evil.csv", "a\n1\n")
        zf.writestr("sub/data.csv", "a\n2\n")
        zf.writestr("other/data.csv", "a\n3\n")          # same base name
        zf.writestr("~$lock.xlsx", "x")
        zf.writestr("readme.exe", "x")
        zf.writestr("nested.zip", "x")
        zf.writestr("C:\\windows\\abs.csv", "a\n4\n")
    dest = tmp_path / "out"
    files = fm.extract_zip(z, dest)
    assert all(f.parent == dest for f in files)
    names = sorted(f.name for f in files)
    assert names == ["abs.csv", "data.csv", "data_2.csv", "evil.csv"]
    assert not (tmp_path.parent / "evil.csv").exists()


def test_extract_zip_limits_and_corruption(tmp_path, monkeypatch):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    with pytest.raises(fm.FileSafetyError):
        fm.extract_zip(bad, tmp_path / "o")
    z = tmp_path / "many.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for i in range(3):
            zf.writestr(f"f{i}.csv", "a\n1\n")
    monkeypatch.setattr(fm, "MAX_ZIP_MEMBERS", 2)
    with pytest.raises(fm.FileSafetyError):
        fm.extract_zip(z, tmp_path / "o2")


# ----------------------------------------------------------------------------- reader: text formats
def test_csv_basic_types_and_leading_zeros(tmp_path):
    p = write_text(tmp_path / "a.csv", "id,qty,price,day,name\n00123,5,1.5,2024-01-05,Ann\n7,6,2.25,2024-02-01,\n")
    df = rd.read_table(p)
    assert df.schema["id"] == pl.String and df["id"].to_list() == ["00123", "7"]
    assert df.schema["qty"] == pl.Int64
    assert df.schema["price"] == pl.Float64
    assert df.schema["day"] == pl.Date
    assert df["name"].to_list() == ["Ann", None]


@pytest.mark.parametrize("sep", [",", ";", "\t", "|"])
def test_delimiter_detection(tmp_path, sep):
    p = write_text(tmp_path / "d.txt", f"a{sep}b{sep}c\n1{sep}2{sep}3\n4{sep}5{sep}6\n")
    assert rd.read_table(p).columns == ["a", "b", "c"]


def test_tsv_extension_forces_tab(tmp_path):
    p = write_text(tmp_path / "d.tsv", "a,x\tb\n1\t2\n")
    assert rd.read_table(p).columns == ["a,x", "b"]


def test_encodings(tmp_path):
    text = "name\nJosé\nZoë\n"
    assert rd.read_table(write_text(tmp_path / "u.csv", text, "utf-8-sig"))["name"].to_list() == ["José", "Zoë"]
    assert rd.read_table(write_text(tmp_path / "w.csv", text, "cp1252"))["name"].to_list() == ["José", "Zoë"]
    assert rd.read_table(write_text(tmp_path / "x.csv", text, "utf-16"))["name"].to_list() == ["José", "Zoë"]


def test_ragged_rows_and_header_repair(tmp_path):
    p = write_text(tmp_path / "r.csv", "a,a,,B,b\n1,2,3,4,5,EXTRA\n6,7\n")
    warnings: list[str] = []
    df = rd.read_table(p, warnings=warnings)
    assert df.columns == ["a", "a_2", "Column_3", "B", "b_2"]
    assert df.height == 2 and df.row(1)[2:] == (None, None, None)
    assert any("renamed" in w for w in warnings) and any("right of the last" in w for w in warnings)


def test_blank_rows_leading_and_trailing(tmp_path):
    p = write_text(tmp_path / "b.csv", ",,\n\na,b\n1,2\n,\n3,4\n,\n,\n")
    df = rd.read_table(p)
    assert df.columns == ["a", "b"] and df.height == 3          # inner blank row kept, trailing dropped
    assert df.row(1) == (None, None)


def test_no_header_mode(tmp_path):
    p = write_text(tmp_path / "n.csv", "1,2\n3,4\n")
    df = rd.read_table(p, has_header=False)
    assert df.columns == ["Column_1", "Column_2"] and df.height == 2


def test_empty_and_missing_files(tmp_path):
    empty = tmp_path / "e.csv"
    empty.write_bytes(b"")
    with pytest.raises(rd.FileReadError, match="empty"):
        rd.read_table(empty)
    only_blank = write_text(tmp_path / "blank.csv", ",,\n,,\n")
    with pytest.raises(rd.FileReadError, match="empty"):
        rd.read_table(only_blank)
    with pytest.raises(rd.FileReadError, match="not found"):
        rd.read_table(tmp_path / "missing.csv")
    with pytest.raises(rd.FileReadError, match="Unsupported"):
        rd.read_table(write_text(tmp_path / "a.exe", "x"))


def test_chunked_streaming_and_cancel(tmp_path):
    lines = "n\n" + "\n".join(str(i) for i in range(1, 1001)) + "\n"
    p = write_text(tmp_path / "big.csv", lines)
    sizes = [f.height for f in rd.iter_chunks(p, chunk_rows=300)]
    assert sizes == [300, 300, 300, 100]
    ctx = JobContext()
    gen = rd.iter_chunks(p, chunk_rows=100, ctx=ctx)
    next(gen)
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        next(gen)


def test_list_sheets_and_estimate_for_csv(tmp_path):
    p = write_text(tmp_path / "s.csv", "a\n1\n2\n3\n")
    sheets = rd.list_sheets(p)
    assert len(sheets) == 1 and sheets[0].rows == 4
    assert rd.estimate_data_rows(p) == 3


# ----------------------------------------------------------------------------- reader: Excel formats
def test_xlsx_roundtrip_types(tmp_path):
    df = pl.DataFrame({
        "id": ["00123", "7"], "n": [1, None], "f": [1.5, 2.5], "d": [dt.date(2024, 1, 5), None],
        "b": [True, False], "ts": [dt.datetime(2024, 1, 5, 3, 4, 5), None], "s": ["x", "y"]})
    p = make_xlsx(tmp_path / "t.xlsx", {"Data": df})
    out = rd.read_table(p)
    assert out.schema["d"] == pl.Date and out["d"].to_list() == [dt.date(2024, 1, 5), None]
    assert out["id"].to_list() == ["00123", "7"]
    assert out["ts"].to_list() == [dt.datetime(2024, 1, 5, 3, 4, 5), None]
    assert out["b"].to_list() == [True, False]
    assert out["n"].to_list() == [1, None]


def test_mixed_type_column_becomes_text(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["mixed"])
    for v in (1, "two", None, 3.5):
        ws.append([v])
    p = tmp_path / "m.xlsx"
    wb.save(p)
    out = rd.read_table(p)
    assert out.schema["mixed"] == pl.String and out["mixed"].to_list() == ["1", "two", None, "3.5"]


def test_sheet_selection_and_errors(tmp_path):
    p = make_xlsx(tmp_path / "s.xlsx", {"Jan": pl.DataFrame({"a": [1]}), "Feb": pl.DataFrame({"a": [2]})})
    assert [s.name for s in rd.list_sheets(p)] == ["Jan", "Feb"]
    assert rd.read_table(p, "feb")["a"].to_list() == [2]          # case-insensitive
    assert rd.read_table(p)["a"].to_list() == [1]                 # default: first sheet
    with pytest.raises(rd.FileReadError, match="Jan, Feb"):
        rd.read_table(p, "Mar")


def test_xlsx_with_wrong_dimensions_and_blank_cells(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["B2"], ws["C2"] = "h1", "h2"          # data starts at B2, A column and row 1 are empty
    ws["B3"], ws["C3"] = 1, 2
    p = tmp_path / "o.xlsx"
    wb.save(p)
    out = rd.read_table(p)
    assert out.height == 1 and out.columns[-2:] == ["h1", "h2"]


def test_formula_cells_return_cached_values(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["a", "b"])
    ws.append([2, "=A2*3"])
    p = tmp_path / "f.xlsx"
    wb.save(p)
    out = rd.read_table(p)
    assert out["b"].to_list() == [None]      # never calculated by Excel -> no cached value (documented limit)


def test_corrupt_and_protected_workbooks(tmp_path):
    junk = tmp_path / "junk.xlsx"
    junk.write_bytes(b"this is not a workbook at all")
    with pytest.raises(rd.FileReadError, match="not a valid Excel"):
        rd.read_table(junk)
    enc = tmp_path / "enc.xlsx"
    enc.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)
    with pytest.raises(rd.FileReadError, match="password"):
        rd.read_table(enc)
    wrong = make_xlsx(tmp_path / "real.xlsx", {"A": pl.DataFrame({"a": [1]})})
    disguised = tmp_path / "disguised.xls"
    shutil.copy(wrong, disguised)
    with pytest.raises(rd.FileReadError, match="XLSX file with an .xls extension"):
        rd.read_table(disguised)
    truncated = tmp_path / "trunc.xlsx"
    truncated.write_bytes(wrong.read_bytes()[:200])
    with pytest.raises(rd.FileReadError):
        rd.read_table(truncated)


def test_xlsm_is_readable(tmp_path):
    src = make_xlsx(tmp_path / "m.xlsx", {"A": pl.DataFrame({"a": [1, 2]})})
    macro = tmp_path / "m.xlsm"
    shutil.copy(src, macro)
    assert rd.read_table(macro)["a"].to_list() == [1, 2]


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not available")
def test_legacy_xls_is_readable(tmp_path):
    src = make_xlsx(tmp_path / "legacy.xlsx", {"People": pl.DataFrame({
        "id": [1, 2], "name": ["Ann", "Bob"], "joined": [dt.date(2020, 5, 17), dt.date(2021, 1, 2)]})})
    outdir = tmp_path / "xls"
    subprocess.run(["soffice", "--headless", "--convert-to", "xls", "--outdir", str(outdir), str(src)],
                   check=True, capture_output=True, timeout=120)
    xls = outdir / "legacy.xls"
    assert [s.name for s in rd.list_sheets(xls)] == ["People"]
    out = rd.read_table(xls)
    assert out["name"].to_list() == ["Ann", "Bob"] and out["id"].to_list() == [1, 2]
    assert out["joined"].to_list() == [dt.date(2020, 5, 17), dt.date(2021, 1, 2)]


def test_open_sources_zip_and_plain(tmp_path):
    csv_path = write_text(tmp_path / "a.csv", "a\n1\n")
    assert [s.display_name for s in rd.open_sources(csv_path, tmp_path / "w")] == ["a.csv"]
    z = tmp_path / "z.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(csv_path, "folder/one.csv")
        zf.writestr("two.tsv", "a\tb\n1\t2\n")
    sources = rd.open_sources(z, tmp_path / "w2")
    assert sorted(s.display_name for s in sources) == ["one.csv", "two.tsv"]
    assert all(rd.read_table(s.path).height == 1 for s in sources)
    empty_zip = tmp_path / "e.zip"
    with zipfile.ZipFile(empty_zip, "w") as zf:
        zf.writestr("note.pdf", "x")
    with pytest.raises(rd.FileReadError, match="no supported"):
        rd.open_sources(empty_zip, tmp_path / "w3")


def test_normalize_headers_cases():
    warnings: list[str] = []
    assert rd.normalize_headers(["ID", "id", None, " Name  x ", 5.0], warnings) == [
        "ID", "id_2", "Column_3", "Name x", "5"]
    assert warnings


# ----------------------------------------------------------------------------- writer
def test_text_is_never_a_formula_and_control_chars_removed(tmp_path):
    import openpyxl
    p = wr.write_table(pl.DataFrame({"t": ["=1+1", "@SUM(A1)", "a\x01b"]}), tmp_path / "t.xlsx").path
    ws = openpyxl.load_workbook(p).active                # normal (non read-only) load keeps formulas as formulas
    assert [c.value for c in ws["A"][1:]] == ["=1+1", "@SUM(A1)", "ab"]
    assert all(c.data_type == "s" for c in ws["A"][1:])


def test_header_formatting_freeze_and_filter(tmp_path):
    import openpyxl
    p = wr.write_table(pl.DataFrame({"a": [1, 2], "b": ["x", "y"]}), tmp_path / "h.xlsx").path
    ws = openpyxl.load_workbook(p).active
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref == "A1:B3"
    assert ws["A1"].font.bold is True


def test_write_without_header(tmp_path):
    p = wr.write_table(pl.DataFrame({"a": [1, 2]}), tmp_path / "nh.xlsx", header=False).path
    assert rd.read_table(p, has_header=False).height == 2


def test_empty_frame_writes_header_only(tmp_path):
    p = wr.write_table(pl.DataFrame({"a": [], "b": []}, schema={"a": pl.Int64, "b": pl.String}),
                       tmp_path / "e.xlsx").path
    assert rd.read_table(p).columns == ["a", "b"]
    assert rd.read_table(p).height == 0


def test_excel_row_limit_overflow_sheets_and_error(tmp_path):
    df = pl.DataFrame({"x": list(range(10))})
    res = wr.write_table(df, tmp_path / "o.xlsx", max_rows_per_sheet=4)
    assert res.sheets == ["Data", "Data_2", "Data_3"] and res.rows == 10
    got = []
    for s in res.sheets:
        got += rd.read_table(res.path, s)["x"].to_list()
    assert got == list(range(10))
    with pytest.raises(wr.ExcelLimitError, match="limit"):
        wr.write_table(df, tmp_path / "e.xlsx", max_rows_per_sheet=4, overflow="error")
    assert not (tmp_path / "e.xlsx").exists()                          # nothing half-written is left behind


def test_chunked_input_matches_single_frame(tmp_path):
    chunks = [pl.DataFrame({"a": [i, i + 1], "b": ["x", "y"]}) for i in range(0, 6, 2)]
    p = wr.write_table(iter(chunks), tmp_path / "c.xlsx").path
    assert rd.read_table(p)["a"].to_list() == [0, 1, 2, 3, 4, 5]


def test_chunk_with_missing_column_is_rejected(tmp_path):
    chunks = [pl.DataFrame({"a": [1], "b": [2]}), pl.DataFrame({"a": [3]})]
    with pytest.raises(wr.WriteError, match="missing"):
        wr.write_table(iter(chunks), tmp_path / "x.xlsx")
    assert leftovers(tmp_path) == []


def test_precision_dates_and_limits_produce_warnings(tmp_path):
    df = pl.DataFrame({"big": [12345678901234567], "when": [dt.date(1850, 1, 1)],
                       "long": ["x" * 40_000], "f": [float("inf")]})
    res = wr.write_table(df, tmp_path / "w.xlsx")
    joined = " ".join(res.warnings)
    assert "15 digits" in joined and "1900" in joined and "32,767" in joined and "NaN" in joined
    out = rd.read_table(res.path)
    assert out["big"].to_list() == ["12345678901234567"]


def test_cancel_leaves_no_files(tmp_path):
    ctx = JobContext()

    def frames():
        yield pl.DataFrame({"a": [1, 2, 3]})
        ctx.cancel()
        yield pl.DataFrame({"a": [4, 5, 6]})

    with pytest.raises(OperationCancelled):
        wr.write_table(frames(), tmp_path / "c.xlsx", ctx=ctx)
    assert leftovers(tmp_path) == []
    with pytest.raises(OperationCancelled):
        ctx2 = JobContext()

        def frames2():
            yield pl.DataFrame({"a": [1]})
            ctx2.cancel()
            yield pl.DataFrame({"a": [2]})

        wr.write_table(frames2(), tmp_path / "c.csv", ctx=ctx2)
    assert leftovers(tmp_path) == []


def test_overwrite_policies_and_protected_inputs(tmp_path):
    df = pl.DataFrame({"a": [1]})
    first = wr.write_table(df, tmp_path / "o.xlsx").path
    second = wr.write_table(df, tmp_path / "o.xlsx").path                 # default policy: rename
    assert first.name == "o.xlsx" and second.name == "o_1.xlsx"
    third = wr.write_table(df, tmp_path / "o.xlsx", policy="overwrite").path
    assert third == first
    with pytest.raises(FileExistsError):
        wr.write_table(df, tmp_path / "o.xlsx", policy="error")
    protected = wr.write_table(df, tmp_path / "in.csv", policy="overwrite").path
    out = wr.write_table(df, protected, policy="overwrite", protected=[protected]).path
    assert out.name == "in_1.csv"


def test_missing_extension_and_unsupported_formats(tmp_path):
    p = wr.write_table(pl.DataFrame({"a": [1]}), tmp_path / "noext", fmt="csv").path
    assert p.name == "noext.csv"
    with pytest.raises(wr.WriteError, match="not supported"):
        wr.write_table(pl.DataFrame({"a": [1]}), tmp_path / "m.xlsm")
    with pytest.raises(wr.WriteError, match="not supported"):
        wr.write_table(pl.DataFrame({"a": [1]}), tmp_path / "m.xls")
    with pytest.raises(wr.WriteError):
        wr.write_table(pl.DataFrame({"a": [1]}), tmp_path / "m.pdf")


@pytest.mark.parametrize("ext,sep", [("csv", ","), ("tsv", "\t"), ("txt", "\t")])
def test_text_output_roundtrip(tmp_path, ext, sep):
    df = pl.DataFrame({"id": ["007", "8"], "note": ['has,comma "and quote"', "line\nbreak"],
                       "ts": [dt.datetime(2024, 1, 5, 3, 4, 5), None]})
    res = wr.write_table(df, tmp_path / f"o.{ext}")
    raw = res.path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and raw.count(b"\xef\xbb\xbf") == 1     # one BOM only
    assert b"2024-01-05 03:04:05\r\n" in raw or b"2024-01-05 03:04:05," in raw
    back = rd.read_table(res.path)
    assert back["id"].to_list() == ["007", "8"]
    assert back["note"].to_list() == ['has,comma "and quote"', "line\nbreak"]
    assert (sep in raw.decode("utf-8-sig").splitlines()[0]) or ext == "csv"


def test_text_output_multiple_chunks_single_header_and_encodings(tmp_path):
    chunks = [pl.DataFrame({"a": [1, 2]}), pl.DataFrame({"a": [3]})]
    res = wr.write_table(iter(chunks), tmp_path / "m.csv", encoding="utf-8")
    assert res.path.read_bytes().decode("utf-8").split("\r\n")[:4] == ["a", "1", "2", "3"] and res.rows == 3
    res2 = wr.write_table(pl.DataFrame({"s": ["café", "日本"]}), tmp_path / "e.csv", encoding="cp1252")
    assert any("replaced" in w for w in res2.warnings)
    assert res2.path.read_bytes().startswith(b"s\r\ncaf\xe9")
    with pytest.raises(wr.WriteError, match="encoding"):
        wr.write_table(pl.DataFrame({"a": [1]}), tmp_path / "z.csv", encoding="nope-9")


def test_write_workbook_sheet_names(tmp_path):
    frame = pl.DataFrame({"a": [1]})
    res = wr.write_workbook({"A/B": frame, "a/b": frame, "x" * 50: frame, "History": frame}, tmp_path / "w.xlsx")
    assert res.sheets[0] == "A_B" and res.sheets[1] == "a_b_2"
    assert all(len(s) <= 31 for s in res.sheets) and res.sheets[3] == "History_"
    assert [s.name for s in rd.list_sheets(res.path)] == res.sheets
    with pytest.raises(wr.WriteError):
        wr.write_workbook({}, tmp_path / "empty.xlsx")


def test_unwritable_target_gives_clear_error(tmp_path):
    blocker = tmp_path / "file_not_folder"
    blocker.write_text("x")
    with pytest.raises((wr.WriteError, OSError, NotADirectoryError)):
        wr.write_table(pl.DataFrame({"a": [1]}), blocker / "x.xlsx")


def test_moderately_large_roundtrip(tmp_path):
    n = 30_000
    df = pl.DataFrame({"i": list(range(n)), "s": [f"row{i}" for i in range(n)], "f": [i / 7 for i in range(n)]})
    res = wr.write_table(df, tmp_path / "big.xlsx")
    assert res.rows == n
    assert rd.list_sheets(res.path)[0].rows == n + 1
    back = rd.read_table(res.path)
    assert back.height == n and back["i"].sum() == df["i"].sum()
    assert back["s"][n - 1] == f"row{n - 1}"
