import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from tests.test_part_i_views import load, wait_for, win  # noqa: F401


def test_registered_with_help(win):
    from app.help_content import HELP
    win.navigate("batch_files")
    assert "batch_files" in HELP and "batch_files" in win._views


def test_save_settings_button_only_on_batchable_operations(win):
    win.navigate("data_cleaning")
    assert not win._views["data_cleaning"].save_settings_btn.isHidden()
    win.navigate("append_data")
    assert win._views["append_data"].save_settings_btn.isHidden()


def test_save_settings_then_batch_end_to_end(win, qapp, tmp_path):
    dirty = pl.DataFrame({"name": ["  a ", "b", None], "n": [1, 2, None]})
    v = load(win, qapp, tmp_path, "data_cleaning", df=dirty, name="sample.xlsx")
    d = v.settings_dict()
    assert not {"sheet", "output_dir", "output_name"} & set(d) and d["has_header"] is True
    v.save_settings("Weekly clean")
    recs = win.ctx.templates.list("data_cleaning")
    assert [r.name for r in recs] == ["Weekly clean"] and recs[0].config["output_format"] == "xlsx"

    files = []
    for i in range(3):
        p = tmp_path / f"in{i}.xlsx"
        wr.write_workbook({"Data": dirty}, p, policy="overwrite")
        files.append(str(p))
    win.navigate("batch_files")
    b = win._views["batch_files"]
    assert b.template.count() == 1 and "Saved" in b.template_info.text()
    b.operation.setCurrentIndex(b.operation.findData("data_cleaning"))
    assert b.template.currentData() == "Weekly clean"
    b.add_files(files)
    assert b.out_dir.text().endswith("batch output")
    b.out_dir.setText(str(tmp_path / "out"))
    b.go_next()
    b.go_next()
    assert wait_for(lambda: b.page == 2 and not b.busy, qapp)
    assert b.plan.can_run and b.plan_table.model().rowCount() == 3 and "3 of 3" in b.plan_summary.text()
    assert b.plan_warnings.text().startswith("⚠ The preview comes from in0.xlsx")
    b.go_next()
    assert wait_for(lambda: b.page == 4, qapp, timeout=20)
    assert b.result.data.done == 3 and b.result_table.model().rowCount() == 3
    outs = sorted(p.name for p in (tmp_path / "out").iterdir())
    assert len(outs) == 4 and any(n.startswith("Batch report") for n in outs)
    assert win.ctx.templates.get("data_cleaning", "Weekly clean", mark_used=False).last_used_at is not None


def test_no_saved_settings_stays_on_page(win, qapp, tmp_path):
    p = tmp_path / "a.xlsx"
    wr.write_workbook({"Data": pl.DataFrame({"x": [1]})}, p, policy="overwrite")
    win.navigate("batch_files")
    b = win._views["batch_files"]
    b.operation.setCurrentIndex(b.operation.findData("row_ops"))
    assert b.template.count() == 0 and "No saved settings" in b.template_info.text()
    b.add_files([str(p)])
    b.go_next()
    b.go_next()
    assert wait_for(lambda: not b.busy, qapp)
    assert b.page == 1 and b.plan is None
    with pytest.raises(ValueError, match="Choose saved settings"):
        b.make_options()


def test_operation_list_and_open_button(win):
    win.navigate("batch_files")
    b = win._views["batch_files"]
    assert b.operation.count() == 14
    b.operation.setCurrentIndex(b.operation.findData("sort_data"))
    b.open_op_btn.click()
    assert win._current_id == "sort_data"
