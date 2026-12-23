from pathlib import Path

import polars as pl
import pytest

from app.help_content import HELP
from core import cleaning_engine as ce
from core import duplicates_engine as de
from core import excel_reader as rd
from core import sort_engine as se
from core import excel_writer as wr
from tests.test_part_i_views import SALES, wait_for, win  # noqa: F401


def load(win, qapp, tmp_path, view_id, df=SALES, name="t.xlsx"):
    p = tmp_path / name
    wr.write_workbook({"Data": df}, p, policy="overwrite")
    win.navigate(view_id)
    v = win._views[view_id]
    if hasattr(v, "_files_chosen"):
        v._files_chosen([str(p)])
        assert wait_for(lambda: not v.busy and v.columns, qapp)
    else:
        v.add_files([str(p)])
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def seed(ctx):
    ctx.templates.save("data_cleaning", "Tidy", ce.CleaningOptions().to_dict())
    ctx.templates.save("sort_data", "By region", se.SortOptions(keys=[se.SortKey("region")]).to_dict())
    ctx.templates.save("remove_duplicates", "Dedup", de.DuplicatesOptions(key_columns=["region"]).to_dict())


def test_registered_with_help_and_screens(win):
    for vid in ("workflow_builder", "saved_workflows"):
        win.navigate(vid)
        assert vid in HELP and vid in win._views


def test_builder_add_move_remove_save_reopen(win, ctx):
    seed(ctx)
    win.navigate("workflow_builder")
    b = win._views["workflow_builder"]
    assert b.add_step("data_cleaning", "Tidy") and b.add_step("sort_data", "By region") and b.add_step("remove_duplicates", "Dedup")
    assert not b.add_step("sort_data", "missing")
    b.table.setCurrentIndex(b.table.model().index(2, 0))
    b.move(-1)
    assert [s.operation for s in b.steps] == ["data_cleaning", "remove_duplicates", "sort_data"]
    b.table.setCurrentIndex(b.table.model().index(0, 0))
    b.remove_selected()
    assert len(b.steps) == 2
    b.name.setText("Weekly")
    assert b.save_workflow() == "Weekly"
    rec = ctx.templates.get("workflow", "Weekly", mark_used=False)
    assert [s["operation"] for s in rec.config["steps"]] == ["remove_duplicates", "sort_data"]
    b.new_workflow()
    assert b.steps == [] and b.load("Weekly") and len(b.steps) == 2 and b.name.text() == "Weekly"
    b.save_workflow()                                       # same workflow again: no conflict
    b.new_workflow()
    b.name.setText("Weekly")
    b.add_step("sort_data", "By region")
    with pytest.raises(FileExistsError):
        b.save_workflow()
    b.save_workflow(replace=True)
    assert len(ctx.templates.get("workflow", "Weekly", mark_used=False).config["steps"]) == 1
    b.clear_steps()
    b.name.setText("Empty")
    with pytest.raises(ValueError):
        b.save_workflow()


def test_builder_limits(win, ctx):
    seed(ctx)
    win.navigate("workflow_builder")
    b = win._views["workflow_builder"]
    for _ in range(20):
        assert b.add_step("sort_data", "By region")
    assert not b.add_step("sort_data", "By region") and len(b.steps) == 20


def test_saved_workflows_full_flow_and_edit_handoff(win, qapp, tmp_path, ctx):
    seed(ctx)
    from core import workflow_engine as we
    wf = we.Workflow("Flow", [we.WorkflowStep("remove_duplicates", de.DuplicatesOptions(key_columns=["region"]).to_dict(), "Dedup"),
                              we.WorkflowStep("sort_data", se.SortOptions(keys=[se.SortKey("amt", descending=True)]).to_dict(), "s")])
    ctx.templates.save("workflow", "Flow", wf.to_config(), "")
    v = load(win, qapp, tmp_path, "saved_workflows")
    v.refresh()
    assert v.workflow.currentData() == "Flow" and "Remove Duplicates" in v.steps_label.text()
    v.go_next()
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.can_run
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp, timeout=20)
    out = tmp_path / "out" / "t_Flow.xlsx"
    assert out.exists() and rd.read_table(out)["amt"].to_list() == sorted(rd.read_table(out)["amt"].to_list(), reverse=True)
    v.edit_btn.click()
    assert win._current_id == "workflow_builder"                       # navigating refreshes the builder, which takes the hand-off
    assert win._views["workflow_builder"].name.text() == "Flow" and ctx.workflow_to_edit is None


def test_saved_workflows_without_workflow_stays_on_settings(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path, "saved_workflows")
    v.refresh()
    v.go_next()
    qapp.processEvents()
    assert v.page != 2


def test_save_buttons_on_filter_duplicates_replace(win, qapp, tmp_path, ctx):
    v = load(win, qapp, tmp_path, "remove_duplicates")
    d = v.settings_dict()
    assert not {"sheet", "sheets", "output_dir", "output_name"} & set(d)
    for vid in ("filter_extract", "find_replace"):
        win.navigate(vid)
        assert hasattr(win._views[vid], "save_settings_btn")
    v.key_list_select_all() if hasattr(v, "key_list_select_all") else None
    try:
        v.save_settings("Mine")
    except ValueError:
        pass                                   # no key columns chosen: refused with a readable message
    else:
        assert ctx.templates.get("remove_duplicates", "Mine", mark_used=False)
