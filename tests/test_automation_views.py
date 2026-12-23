import datetime as dt

import pytest

from app.help_content import HELP
from core import automation_engine as ae
from core import excel_reader as rd
from tests.test_automation_engine import SORT, batch_spec, make
from tests.test_part_i_views import wait_for, win  # noqa: F401
from ui.views.batch_jobs_view import JobEditorDialog

D = dt.datetime


def seed(ctx, tmp_path, name="Daily"):
    ctx.templates.save("sort_data", "S", SORT)
    make(tmp_path / "in", "a.xlsx", [2, 1])
    return ctx.automation.save_job(name, batch_spec(tmp_path))


def select(v, *job_ids):
    v.table.clearSelection()
    sm = v.table.selectionModel()
    for r in range(v.table.model().rowCount()):
        rec = v.table.record_model.row_at(v.table.proxy.mapToSource(v.table.model().index(r, 0)).row())
        if rec["id"] in job_ids:
            sm.select(v.table.model().index(r, 0), sm.SelectionFlag.Select | sm.SelectionFlag.Rows)


def test_registered_with_help(win):
    for vid in ("batch_jobs", "scheduled_tasks"):
        win.navigate(vid)
        assert vid in HELP and vid in win._views


def test_batch_jobs_list_save_edit_duplicate_delete(win, ctx, tmp_path):
    seed(ctx, tmp_path)
    win.navigate("batch_jobs")
    v = win._views["batch_jobs"]
    v.refresh()
    assert v.table.record_model.rowCount() == 1 and v.queue_label.text() == "Nothing is running or waiting."
    jid = v.save_job("Second", batch_spec(tmp_path, template="S"))
    assert v.table.record_model.rowCount() == 2
    with pytest.raises(ae.AutomationConfigError):
        v.save_job("Second", batch_spec(tmp_path))
    select(v, jid)
    assert v.selected_ids() == [jid] and v.edit_btn.isEnabled()
    v.duplicate_selected()
    assert {j.name for j in ctx.automation.list_jobs()} == {"Daily", "Second", "Second copy"}
    select(v, jid)
    assert v.delete_selected() == 1 and ctx.automation.get(jid) is None
    select(v)
    assert not v.run_btn.isEnabled() and not v.delete_btn.isEnabled()


def test_run_selected_queue_history_and_detail(win, qapp, ctx, tmp_path):
    a = seed(ctx, tmp_path, "Good")
    b = ctx.automation.save_job("Broken", batch_spec(tmp_path, template="nope"))
    win.navigate("batch_jobs")
    v = win._views["batch_jobs"]
    v.refresh()
    select(v, a, b)
    assert v.run_selected() == 2 and "Running" in v.queue_label.text()
    assert v.run_selected() == 0                                        # both already queued
    assert wait_for(lambda: not win.automation.busy and not win.automation.queue, qapp)
    v.reload()
    assert v.history.record_model.rowCount() == 2
    rows = {r["job"]: r for r in (v.history.record_model.row_at(i) for i in range(2))}
    assert rows["Good"]["status"] == "Succeeded" and rows["Broken"]["status"] == "Failed"
    assert "no longer exist" in rows["Broken"]["message"]
    v.h_status.setCurrentIndex(v.h_status.findData("failed"))
    assert v.history.record_model.rowCount() == 1
    v.h_status.setCurrentIndex(0)
    v.h_search.setText("zzz")
    assert v.history.record_model.rowCount() == 0
    v.h_search.clear()
    v.history.selectRow(0)
    v._show_detail()
    assert v.detail.text()
    # forget processed files -> processed again
    select(v, a)
    assert v.forget_selected() == 1
    assert v.run_selected() == 1 and wait_for(lambda: not win.automation.busy, qapp)
    assert ctx.automation.runs(job_id=a)[0].status == "success"


def test_check_selected_writes_nothing(win, qapp, ctx, tmp_path):
    a = seed(ctx, tmp_path)
    win.navigate("batch_jobs")
    v = win._views["batch_jobs"]
    v.refresh()
    select(v, a)
    assert v.run_selected(dry_run=True) == 1 and wait_for(lambda: not win.automation.busy, qapp)
    assert ctx.automation.runs()[0].status == "checked" and not (tmp_path / "out").exists()


def test_cannot_delete_running_job(win, qapp, ctx, tmp_path):
    a = seed(ctx, tmp_path)
    win.navigate("batch_jobs")
    v = win._views["batch_jobs"]
    v.refresh()
    select(v, a)
    v.run_selected()
    v.delete_selected()
    assert ctx.automation.get(a) is not None
    assert wait_for(lambda: not win.automation.busy, qapp)


def test_editor_dialog_round_trip_and_validation(win, ctx, tmp_path):
    ctx.templates.save("sort_data", "S", SORT)
    from core import workflow_engine as we
    ctx.templates.save("workflow", "W", we.Workflow("W", [we.WorkflowStep("sort_data", SORT, "S")]).to_config())
    d = JobEditorDialog(ctx, "", None)
    assert d.template.count() == 0 or d.template.currentData() in (None, "S")
    d.operation.setCurrentIndex(d.operation.findData("sort_data"))
    d.reload_choices()
    d.name.setText("Mine")
    d.folder.setText(str(tmp_path / "in"))
    d.out_dir.setText(str(tmp_path / "out"))
    spec = d.spec()
    assert spec.kind == "batch" and spec.template == "S" and spec.operation == "sort_data"
    ae.validate_spec(spec)
    d.kind.setCurrentIndex(d.kind.findData("workflow"))
    assert d.spec().workflow == "W" and d.spec().operation == "" and d.spec().kind == "workflow"
    d.input_mode.setCurrentIndex(d.input_mode.findData("files"))
    d.add_file_paths([str(tmp_path / "x.xlsx"), str(tmp_path / "X.xlsx")])
    assert d.spec().files == [str(tmp_path / "x.xlsx")]
    d2 = JobEditorDialog(ctx, "Mine", ae.JobSpec(**{**d.spec().to_dict(), "workflow": "Gone"}))
    assert d2.workflow.currentData() == "Gone" and "not found" in d2.workflow.currentText()
    d3 = JobEditorDialog(ctx, "Mine", batch_spec(tmp_path, template="S", operation="sort_data", only_new=False, recursive=True,
                                                 on_error="stop", overwrite="error", output_format="csv", sheet="Data"))
    s3 = d3.spec()
    assert (s3.only_new, s3.recursive, s3.on_error, s3.overwrite, s3.output_format, s3.sheet) == (False, True, "stop", "error", "csv", "Data")
    d3.name.setText("")
    d3._accept()
    assert d3.result() == 0 and "name" in d3.message.text()


def test_scheduled_tasks_flow(win, qapp, ctx, tmp_path):
    a = seed(ctx, tmp_path)
    win.navigate("scheduled_tasks")
    v = win._views["scheduled_tasks"]
    v.refresh()
    assert v.table.record_model.rowCount() == 1 and "PAUSED" in v.state_label.text()
    v.toggle_scheduler()
    assert win.automation.scheduler_running and "ON" in v.state_label.text()
    v.toggle_scheduler()
    assert not win.automation.scheduler_running
    v.select_job(a)
    assert v.selected_job().id == a and v.save_btn.isEnabled()
    v.kind.setCurrentIndex(v.kind.findData("weekly"))
    v.time.setText("07:30")
    for i, cb in enumerate(v.days):
        cb.setChecked(i in (0, 2))
    assert "Mon, Wed at 07:30" in v.next_label.text()
    v.save_clicked()
    job = ctx.automation.get(a)
    assert job.scheduled and job.schedule.days == [0, 2] and job.next_run_at
    assert v.table.record_model.row_at(0)["on"] == "On"
    # bad input is reported and nothing changes
    v.time.setText("99:99")
    assert "HH:MM" in v.next_label.text()
    v.save_clicked()
    assert ctx.automation.get(a).schedule.time == "07:30"
    v.switch_off()
    assert not ctx.automation.get(a).enabled
    # run now + due
    assert v.run_now() and wait_for(lambda: not win.automation.busy, qapp)
    ctx.automation.set_schedule(a, ae.Schedule("interval", every_minutes=5), True, D.now() - dt.timedelta(minutes=6))
    v.reload()
    assert v.run_due() == 1 and wait_for(lambda: not win.automation.busy, qapp)
    v.reload()
    assert v.history.record_model.rowCount() >= 1
    assert v.history.record_model.row_at(0)["trigger"] in ("Schedule", "Schedule (late)")


def test_scheduled_view_selected_job_loads_form(win, ctx, tmp_path):
    a = seed(ctx, tmp_path)
    ctx.automation.set_schedule(a, ae.Schedule("daily", time="21:15", catch_up=True), True, D(2026, 12, 21, 8, 0))
    win.navigate("scheduled_tasks")
    v = win._views["scheduled_tasks"]
    v.refresh()
    v.select_job(a)
    assert v.kind.currentData() == "daily" and v.time.text() == "21:15" and v.catch_up.isChecked()
    v.kind.setCurrentIndex(v.kind.findData("once"))
    v.at.setText("2020-01-01 10:00")
    v.save_clicked()                                   # in the past: refused, schedule unchanged
    assert ctx.automation.get(a).schedule.type == "daily"
