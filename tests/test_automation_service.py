import datetime as dt
import time
from pathlib import Path

import pytest

from core import automation_engine as ae
from core import excel_reader as rd
from core import sort_engine as se
from tests.test_automation_engine import SORT, batch_spec, make
from tests.test_part_i_views import wait_for, win  # noqa: F401

D = dt.datetime


def new_job(ctx, tmp_path, name="J", **kw):
    return ctx.automation.save_job(name, batch_spec(tmp_path, **kw))


def test_job_crud_unique_names_and_duplicate(ctx, tmp_path):
    svc = ctx.automation
    a = new_job(ctx, tmp_path, "Alpha")
    with pytest.raises(ae.AutomationConfigError, match="already exists"):
        new_job(ctx, tmp_path, "alpha")
    b = new_job(ctx, tmp_path, "Beta")
    assert [j.name for j in svc.list_jobs()] == ["Alpha", "Beta"]
    svc.save_job("Alpha 2", batch_spec(tmp_path, template="T"), job_id=a)
    got = svc.get(a)
    assert got.name == "Alpha 2" and got.spec.template == "T" and got.kind == "batch" and not got.enabled
    with pytest.raises(ae.AutomationConfigError):
        svc.save_job("Beta", batch_spec(tmp_path), job_id=a)
    with pytest.raises(ae.AutomationConfigError, match="Choose the saved settings"):
        svc.save_job("X", batch_spec(tmp_path, template=""))
    c = svc.duplicate(b)
    assert svc.get(c).name == "Beta copy" and svc.get(svc.duplicate(b)).name == "Beta copy 2"
    svc.delete_job(b)
    assert svc.get(b) is None and svc.get_by_name("beta") is None


def test_schedule_due_and_advance(ctx, tmp_path):
    svc = ctx.automation
    j = new_job(ctx, tmp_path)
    now = D(2026, 12, 21, 10, 0)
    nxt = svc.set_schedule(j, ae.Schedule("daily", time="11:00"), True, now)
    assert nxt == "2026-12-21T11:00:00" and svc.get(j).scheduled
    assert svc.due_jobs(D(2026, 12, 21, 10, 59)) == [] and [x.id for x in svc.due_jobs(D(2026, 12, 21, 11, 0))] == [j]
    svc.advance_schedule(j, D(2026, 12, 21, 11, 1))
    assert svc.get(j).next_run_at == "2026-12-22T11:00:00"
    svc.set_schedule(j, ae.Schedule("daily", time="11:00"), False, now)
    assert not svc.get(j).enabled and svc.get(j).next_run_at is None and svc.due_jobs(D(2030, 1, 1)) == []
    # a one-time schedule switches itself off after it ran
    svc.set_schedule(j, ae.Schedule("once", at="2026-12-21 12:00"), True, now)
    svc.advance_schedule(j, D(2026, 12, 21, 12, 5))
    assert not svc.get(j).enabled and svc.get(j).next_run_at is None
    with pytest.raises(ae.AutomationConfigError, match="already passed"):
        svc.set_schedule(j, ae.Schedule("once", at="2026-12-20 12:00"), True, now)
    with pytest.raises(ae.AutomationConfigError):
        svc.set_schedule(j, ae.Schedule("daily", time="99"), True, now)
    svc.set_schedule(j, ae.Schedule("manual"), True, now)
    assert not svc.get(j).enabled


def test_runs_history_filters_and_survive_job_delete(ctx, tmp_path):
    svc = ctx.automation
    j = new_job(ctx, tmp_path, "Nightly")
    svc.record_run(j, "Nightly", "batch", "manual", "success", "2026-12-21T10:00:00", files_total=3, files_done=3, summary="ok")
    svc.record_run(j, "Nightly", "batch", "scheduled", "failed", "2026-12-21T11:00:00", error="folder missing")
    svc.record_run(j, "Nightly", "batch", "check", "checked", "2026-12-21T12:00:00", summary="Check only")
    assert [r.status for r in svc.runs()] == ["checked", "failed", "success"]
    assert [r.status for r in svc.runs(status="failed")] == ["failed"]
    assert [r.trigger for r in svc.runs(trigger="scheduled")] == ["scheduled"]
    assert [r.status for r in svc.runs(search="folder")] == ["failed"]
    job = svc.get(j)
    assert job.last_status == "failed"                      # a check does not change 'last run'
    svc.delete_job(j)
    assert len(svc.runs()) == 3 and svc.runs()[0].job_id is None
    assert svc.clear_runs() == 3 and svc.runs() == []


def test_seen_files(ctx, tmp_path):
    svc = ctx.automation
    j = new_job(ctx, tmp_path)
    svc.mark_seen(j, [("a", 1, 2), ("b", 3, 4)])
    svc.mark_seen(j, [("a", 9, 9)])
    assert svc.seen(j) == {"a": (9, 9), "b": (3, 4)}
    assert svc.clear_seen(j) == 2 and svc.seen(j) == {}


# ------------------------------------------------------------------ runner (background queue + scheduler)
def setup_job(ctx, tmp_path, name="J", **kw):
    ctx.templates.save("sort_data", "S", SORT)
    make(tmp_path / "in", "a.xlsx", [2, 1])
    return new_job(ctx, tmp_path, name, **kw)


def test_runner_runs_job_records_history_and_skips_processed(win, qapp, ctx, tmp_path):
    j = setup_job(ctx, tmp_path)
    r = win.automation
    assert r.enqueue(j) and not r.enqueue(j)                          # already queued
    assert wait_for(lambda: not r.busy and not r.queue, qapp)
    run = ctx.automation.runs()[0]
    assert (run.status, run.trigger, run.files_done) == ("success", "manual", 1)
    assert rd.read_table(tmp_path / "out" / "a_sorted.xlsx")["k"].to_list() == [1, 2]
    assert ctx.automation.get(j).last_status == "success"
    ops = [h["operation"] for h in ctx.history.audit_rows()]
    assert "automation_job" in ops
    assert r.enqueue(j) and wait_for(lambda: not r.busy, qapp)
    assert ctx.automation.runs()[0].status == "skipped" and len(list((tmp_path / "out").glob("*.xlsx"))) == 1
    assert r.enqueue(j, dry_run=True) and wait_for(lambda: not r.busy, qapp)
    assert ctx.automation.runs()[0].status == "skipped"               # nothing new, so nothing to check


def test_runner_check_only_writes_nothing(win, qapp, ctx, tmp_path):
    j = setup_job(ctx, tmp_path)
    assert win.automation.enqueue(j, dry_run=True) and wait_for(lambda: not win.automation.busy, qapp)
    run = ctx.automation.runs()[0]
    assert (run.status, run.trigger) == ("checked", "check") and not (tmp_path / "out").exists()
    assert ctx.automation.get(j).last_status == ""


def test_runner_queue_runs_in_order_and_failure_does_not_block(win, qapp, ctx, tmp_path):
    good = setup_job(ctx, tmp_path, "Good")
    bad = new_job(ctx, tmp_path, "Bad", template="missing", folder=str(tmp_path / "in"))
    r = win.automation
    assert r.enqueue(bad) and r.enqueue(good) and len(r.queue) + (1 if r.current else 0) == 2
    assert wait_for(lambda: not r.busy and not r.queue, qapp)
    runs = list(reversed(ctx.automation.runs()))
    assert [(x.job_name, x.status) for x in runs] == [("Bad", "failed"), ("Good", "success")]
    assert "no longer exist" in runs[0].error


def test_runner_cancel_and_clear_queue(win, qapp, ctx, tmp_path):
    j1 = setup_job(ctx, tmp_path, "One")
    j2 = new_job(ctx, tmp_path, "Two")
    r = win.automation
    r.enqueue(j1)
    r.enqueue(j2)
    assert r.clear_queue() >= 0
    r.cancel_current()
    assert wait_for(lambda: not r.busy, qapp)
    assert not r.queue and r.enqueue(j2) is True
    assert wait_for(lambda: not r.busy, qapp)


def test_tick_runs_due_jobs_and_reschedules(win, qapp, ctx, tmp_path):
    j = setup_job(ctx, tmp_path)
    ctx.automation.set_schedule(j, ae.Schedule("daily", time="09:00"), True, D(2026, 12, 21, 8, 0))
    r = win.automation
    assert r.tick(D(2026, 12, 21, 8, 30)) == 0
    assert r.tick(D(2026, 12, 21, 9, 1)) == 1
    assert wait_for(lambda: not r.busy, qapp)
    run = ctx.automation.runs()[0]
    assert run.trigger == "scheduled" and run.status == "success"
    assert ctx.automation.get(j).next_run_at == "2026-12-22T09:00:00"


def test_tick_missed_run_skipped_unless_catch_up(win, qapp, ctx, tmp_path):
    j = setup_job(ctx, tmp_path, "Missed")
    k = setup_job_two(ctx, tmp_path)
    for jid, catch in ((j, False), (k, True)):
        ctx.automation.set_schedule(jid, ae.Schedule("daily", time="09:00", catch_up=catch), True, D(2026, 12, 21, 8, 0))
    r = win.automation
    assert r.tick(D(2026, 12, 21, 14, 0)) == 1                         # 5 hours late: only the catch-up job runs
    assert wait_for(lambda: not r.busy, qapp)
    by = {x.job_name: x for x in ctx.automation.runs()}
    assert by["Missed"].status == "skipped" and by["Missed"].trigger == "missed" and "Missed while" in by["Missed"].summary
    assert by["CatchUp"].trigger == "missed" and by["CatchUp"].status in ("success", "skipped")
    assert ctx.automation.get(j).next_run_at == "2026-12-22T09:00:00"


def setup_job_two(ctx, tmp_path):
    return new_job(ctx, tmp_path, "CatchUp", output_dir=str(tmp_path / "out2"))


def test_scheduler_timer_controls(win):
    r = win.automation
    assert not r.scheduler_running
    r.start_scheduler(60000)
    assert r.scheduler_running
    r.stop_scheduler()
    assert not r.scheduler_running
