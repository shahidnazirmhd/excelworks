from pathlib import Path

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import split_engine as se
from core.job import JobContext, OperationCancelled
from core.split_engine import SplitConfigError, SplitError, SplitOptions


def make_src(tmp_path, n=100, name="data.xlsx", fmt=None):
    df = pl.DataFrame({"id": list(range(1, n + 1)),
                       "region": [["N", "S", "", None, "E"][i % 5] for i in range(n)],
                       "year": [2020 + i % 2 for i in range(n)],
                       "txt": [f"row {i}" for i in range(n)]})
    p = tmp_path / name
    if name.endswith(".xlsx"):
        wr.write_workbook({"Data": df}, p, policy="overwrite")
    else:
        wr.write_table(df, p, fmt=name.rsplit(".", 1)[1], policy="overwrite")
    return p, df


def opts(tmp_path, **kw):
    kw.setdefault("output_dir", str(tmp_path / "out"))
    return SplitOptions(**kw)


def files_in(folder):
    return sorted(p.name for p in Path(folder).iterdir())


def test_rows_plan_does_not_touch_disk(tmp_path):
    src, _ = make_src(tmp_path, 100)
    plan = se.plan_split(src, opts(tmp_path, mode="rows", rows_per_file=30))
    assert [f.rows for f in plan.files] == [30, 30, 30, 10]
    assert not (tmp_path / "out").exists()
    assert plan.files[0].name == "data_part001.xlsx"
    assert plan.to_rows()[0]["status"] == "New"


def test_rows_execute_headers_and_content(tmp_path):
    src, df = make_src(tmp_path, 100)
    res = se.run_split(JobContext(), src, opts(tmp_path, mode="rows", rows_per_file=40))
    outs = res.output_files
    assert len(outs) == 3 and res.records == 100
    assert all(Path(o).parent.name == "data_split" for o in outs)
    parts = [rd.read_table(o) for o in outs]
    assert all(p.columns == df.columns for p in parts)
    assert pl.concat(parts)["id"].to_list() == df["id"].to_list()
    assert not [n for n in files_in(Path(outs[0]).parent) if n.startswith(".")]


def test_parts_even_distribution(tmp_path):
    src, _ = make_src(tmp_path, 10)
    plan = se.plan_split(src, opts(tmp_path, mode="parts", parts=3))
    assert [f.rows for f in plan.files] == [4, 3, 3]
    plan = se.plan_split(src, opts(tmp_path, mode="parts", parts=50))
    assert plan.file_count == 10 and any("Only 10" in w for w in plan.warnings)


def test_values_single_with_blanks(tmp_path):
    src, df = make_src(tmp_path, 100)
    plan = se.plan_split(src, opts(tmp_path, mode="values", columns=["region"]))
    names = [f.name for f in plan.files]
    assert names == ["data_N.xlsx", "data_S.xlsx", "data_blank.xlsx", "data_E.xlsx"]
    assert [f.rows for f in plan.files] == [20, 20, 40, 20]      # "" and None share one group
    res = se.execute_split(JobContext(), plan)
    blank = rd.read_table([o for o in res.output_files if o.endswith("blank.xlsx")][0])
    assert blank.height == 40 and blank.columns == df.columns


def test_values_sorted_and_multi(tmp_path):
    src, _ = make_src(tmp_path, 100)
    plan = se.plan_split(src, opts(tmp_path, mode="values", columns=["REGION", "year"], sort_values=True,
                                   naming="{name}_{value1}-{value2}"))
    assert plan.files[0].name.startswith("data_E-2020") and plan.files[-1].name.startswith("data_blank")
    assert len({f.name.lower() for f in plan.files}) == plan.file_count
    assert "region = E" in plan.files[0].label


def test_values_unsafe_and_colliding_names(tmp_path):
    df = pl.DataFrame({"k": ["a/b", "a:b", "a?b", "CON", "con"], "v": [1, 2, 3, 4, 5]})
    src = tmp_path / "x.xlsx"
    wr.write_workbook({"S": df}, src, policy="overwrite")
    plan = se.plan_split(src, opts(tmp_path, mode="values", columns=["k"]))
    names = [f.name.lower() for f in plan.files]
    assert len(set(names)) == len(names)
    assert all(not any(c in n for c in '/\\:?*"<>|') for n in names)
    assert any("already taken" in w for w in plan.warnings)


def test_values_unknown_column_and_max_files(tmp_path):
    src, _ = make_src(tmp_path, 100)
    with pytest.raises(SplitConfigError, match="not found"):
        se.plan_split(src, opts(tmp_path, mode="values", columns=["nope"]))
    with pytest.raises(SplitConfigError, match="limit"):
        se.plan_split(src, opts(tmp_path, mode="values", columns=["id"], max_files=10))
    with pytest.raises(SplitConfigError, match="limit"):
        se.plan_split(src, opts(tmp_path, mode="rows", rows_per_file=1, max_files=10))


def test_size_mode_csv(tmp_path):
    df = pl.DataFrame({"id": list(range(20000)), "t": [f"some text value {i}" for i in range(20000)]})
    src = tmp_path / "big.csv"
    wr.write_table(df, src, fmt="csv", policy="overwrite")
    plan = se.plan_split(src, opts(tmp_path, mode="size", target_mb=0.1, output_format="csv"))
    assert plan.approximate and plan.file_count > 3
    res = se.execute_split(JobContext(), plan)
    sizes = [Path(o).stat().st_size for o in res.output_files[:-1]]
    assert all(0.8 * 102400 < s < 1.2 * 102400 for s in sizes)
    assert sum(pl.read_csv(o).height for o in res.output_files) == 20000


def test_size_mode_xlsx_runs(tmp_path):
    src, _ = make_src(tmp_path, 3000)
    plan = se.plan_split(src, opts(tmp_path, mode="size", target_mb=0.05))
    res = se.execute_split(JobContext(), plan)
    assert len(res.output_files) == plan.file_count >= 2


def test_sheets_mode(tmp_path):
    src = tmp_path / "wb.xlsx"
    wr.write_workbook({"Jan": pl.DataFrame({"a": [1, 2]}), "Feb": pl.DataFrame({"a": [3]}),
                       "Empty": pl.DataFrame({"a": []}, schema={"a": pl.Int64}),
                       "Mar": pl.DataFrame({"a": [4, 5, 6]})}, src, policy="overwrite")
    plan = se.plan_split(src, opts(tmp_path, mode="sheets"))
    assert [f.name for f in plan.files][:2] == ["wb_Jan.xlsx", "wb_Feb.xlsx"]
    res = se.execute_split(JobContext(), plan)
    assert rd.read_table(res.output_files[0])["a"].to_list() == [1, 2]
    two = se.plan_split(src, opts(tmp_path, mode="sheets", sheets_per_file=2, sheets=["Jan", "Mar", "Feb"],
                                  naming="{name}_{n}"))
    assert two.file_count == 2 and two.files[0].sheets == ("Jan", "Mar")
    res = se.execute_split(JobContext(), two)
    assert [s.name for s in rd.list_sheets(res.output_files[0])] == ["Jan", "Mar"]


def test_sheets_mode_errors(tmp_path):
    src, _ = make_src(tmp_path, 5, "a.csv")
    with pytest.raises(SplitConfigError, match="single table"):
        se.plan_split(src, opts(tmp_path, mode="sheets"))
    x, _ = make_src(tmp_path, 5)
    with pytest.raises(SplitConfigError, match="Only XLSX"):
        se.plan_split(x, opts(tmp_path, mode="sheets", sheets_per_file=2, output_format="csv"))
    with pytest.raises(SplitConfigError, match="Worksheet 'zzz'"):
        se.plan_split(x, opts(tmp_path, mode="sheets", sheets=["zzz"]))


def test_preserve_formatting(tmp_path):
    import openpyxl
    from openpyxl.styles import Font
    src = tmp_path / "f.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "A"
    wb["A"]["A1"] = "bold"
    wb["A"]["A1"].font = Font(bold=True)
    wb.create_sheet("B")["A1"] = 2
    wb.save(src)
    plan = se.plan_split(src, opts(tmp_path, mode="sheets", preserve_formatting=True))
    res = se.execute_split(JobContext(), plan)
    wb2 = openpyxl.load_workbook(res.output_files[0])
    assert wb2.sheetnames == ["A"] and wb2["A"]["A1"].font.bold
    with pytest.raises(SplitConfigError):
        se.plan_split(src, opts(tmp_path, mode="rows", preserve_formatting=True))


@pytest.mark.parametrize("fmt", ["csv", "tsv", "txt"])
def test_text_output_formats(tmp_path, fmt):
    src, _ = make_src(tmp_path, 10)
    res = se.run_split(JobContext(), src, opts(tmp_path, mode="parts", parts=2, output_format=fmt))
    assert all(o.endswith("." + fmt) for o in res.output_files)
    assert sum(rd.read_table(o).height for o in res.output_files) == 10


def test_has_header_false(tmp_path):
    src = tmp_path / "nh.csv"
    src.write_text("1,a\n2,b\n3,c\n")
    res = se.run_split(JobContext(), src, opts(tmp_path, mode="rows", rows_per_file=2, has_header=False,
                                               output_format="csv"))
    assert sum(len(Path(o).read_text(encoding="utf-8-sig").splitlines()) for o in res.output_files) == 3


def test_naming_tokens_and_validation(tmp_path):
    src, _ = make_src(tmp_path, 10)
    plan = se.plan_split(src, opts(tmp_path, mode="rows", rows_per_file=5, naming="{name}-{n:02d}of{count}_{start}_{end}"))
    assert plan.files[1].name == "data-02of2_6_10.xlsx"
    for bad in ("{bogus}", "{name.__class__}", "{name", "{n[0]}"):
        with pytest.raises(SplitConfigError):
            se.plan_split(src, opts(tmp_path, mode="rows", naming=bad))
    plan = se.plan_split(src, opts(tmp_path, mode="rows", rows_per_file=3, naming="same"))
    assert len({f.name for f in plan.files}) == plan.file_count
    assert any("no placeholder" in w for w in plan.warnings)


def test_option_validation(tmp_path):
    src, _ = make_src(tmp_path, 10)
    for kw in ({"rows_per_file": 0}, {"mode": "parts", "parts": 0}, {"mode": "size", "target_mb": 0},
               {"mode": "values", "columns": []}, {"mode": "nope"}, {"output_format": "pdf"},
               {"overwrite": "x"}, {"output_dir": ""}):
        with pytest.raises(SplitConfigError):
            se.plan_split(src, opts(tmp_path, **kw))


def test_options_roundtrip():
    o = SplitOptions(mode="values", columns=["a"], junk=1) if False else SplitOptions(mode="values", columns=["a"])
    assert SplitOptions.from_dict({**o.to_dict(), "unknown": 1}) == o


def test_overwrite_policies(tmp_path):
    src, _ = make_src(tmp_path, 10)
    o = opts(tmp_path, mode="parts", parts=2)
    se.run_split(JobContext(), src, o)
    folder = tmp_path / "out" / "data_split"
    first = {p.name: p.stat().st_mtime_ns for p in folder.iterdir()}
    # rename: new files get new names
    plan = se.plan_split(src, o)
    assert plan.files[0].name == "data_part001_2.xlsx"
    se.execute_split(JobContext(), plan)
    assert len(files_in(folder)) == 4
    # overwrite: same names, replaced
    o2 = opts(tmp_path, mode="parts", parts=2, overwrite="overwrite")
    plan = se.plan_split(src, o2)
    assert plan.files[0].will_overwrite and plan.to_rows()[0]["status"] == "Overwrites existing file"
    se.execute_split(JobContext(), plan)
    assert len(files_in(folder)) == 4
    assert (folder / "data_part001.xlsx").stat().st_mtime_ns != first["data_part001.xlsx"]
    # error: refuses and changes nothing
    o3 = opts(tmp_path, mode="parts", parts=2, overwrite="error")
    plan = se.plan_split(src, o3)
    assert plan.conflicts
    with pytest.raises(FileExistsError):
        se.execute_split(JobContext(), plan)
    assert len(files_in(folder)) == 4


def test_source_is_never_overwritten(tmp_path):
    src, df = make_src(tmp_path, 4)
    o = SplitOptions(mode="sheets", output_dir=str(tmp_path), use_subfolder=False, overwrite="overwrite",
                     naming="data")
    plan = se.plan_split(src, o)
    assert plan.files[0].path != src
    se.execute_split(JobContext(), plan)
    assert rd.read_table(src).height == 4 and (tmp_path / "data_2.xlsx").exists()


def test_cancel_leaves_nothing(tmp_path):
    src, _ = make_src(tmp_path, 200)
    plan = se.plan_split(src, opts(tmp_path, mode="rows", rows_per_file=20))
    ctx = JobContext(lambda pct, msg: ctx.cancel() if "part004" in msg else None)
    with pytest.raises(OperationCancelled):
        se.execute_split(ctx, plan)
    assert not (tmp_path / "out").exists()
    from app.config import temp_dir
    assert list(temp_dir().iterdir()) == []


def test_cancel_in_existing_folder_keeps_old_files(tmp_path):
    src, _ = make_src(tmp_path, 100)
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("x")
    plan = se.plan_split(src, opts(tmp_path, mode="rows", rows_per_file=20, use_subfolder=False))
    ctx = JobContext(lambda pct, msg: ctx.cancel() if "part003" in msg else None)
    with pytest.raises(OperationCancelled):
        se.execute_split(ctx, plan)
    assert files_in(out) == ["keep.txt"]


def test_commit_failure_rolls_back(tmp_path, monkeypatch):
    src, _ = make_src(tmp_path, 40)
    o = opts(tmp_path, mode="rows", rows_per_file=10, overwrite="overwrite")
    se.run_split(JobContext(), src, o)
    folder = tmp_path / "out" / "data_split"
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    plan = se.plan_split(src, o)
    real, calls = se._move, {"n": 0}

    def flaky(a, b):
        calls["n"] += 1
        if calls["n"] == 6:
            raise OSError("disk exploded")
        real(a, b)
    monkeypatch.setattr(se, "_move", flaky)
    with pytest.raises(OSError):
        se.execute_split(JobContext(), plan)
    monkeypatch.undo()
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


def test_released_plan_rereads_and_detects_change(tmp_path):
    src, _ = make_src(tmp_path, 30)
    plan = se.plan_split(src, opts(tmp_path, mode="rows", rows_per_file=10))
    plan.release()
    res = se.execute_split(JobContext(), plan)
    assert len(res.output_files) == 3
    plan2 = se.plan_split(src, opts(tmp_path, mode="rows", rows_per_file=10, overwrite="overwrite"))
    plan2.release()
    make_src(tmp_path, 31)
    with pytest.raises(SplitError, match="changed"):
        se.execute_split(JobContext(), plan2)


def test_disk_space_check(tmp_path, monkeypatch):
    src, _ = make_src(tmp_path, 30)
    plan = se.plan_split(src, opts(tmp_path, mode="rows", rows_per_file=10))
    import collections
    usage = collections.namedtuple("u", "total used free")
    monkeypatch.setattr(se.shutil, "disk_usage", lambda p: usage(10, 10, 0))
    with pytest.raises(SplitError, match="disk space"):
        se.execute_split(JobContext(), plan)
    assert not (tmp_path / "out").exists()


def test_xlsx_row_cap_warning(tmp_path):
    src, _ = make_src(tmp_path, 20)
    plan = se.plan_split(src, opts(tmp_path, mode="rows", rows_per_file=2_000_000))
    assert any("reduced" in w for w in plan.warnings) and plan.file_count == 1


def test_zip_and_empty_rejected(tmp_path):
    src = tmp_path / "e.csv"
    src.write_text("a,b\n")
    with pytest.raises(SplitConfigError, match="no data rows"):
        se.plan_split(src, opts(tmp_path))


def test_job_manager_integration(tmp_path):
    from app.context import AppContext
    from workers.processing_worker import JobManager
    src, _ = make_src(tmp_path, 20)
    app = AppContext.create(tmp_path / "t.db")
    jm = JobManager(app.history)
    ctx = JobContext()
    plan_res = se.plan_job(ctx, src, opts(tmp_path, mode="parts", parts=2))
    assert plan_res.data.file_count == 2
    assert not (tmp_path / "out").exists()
