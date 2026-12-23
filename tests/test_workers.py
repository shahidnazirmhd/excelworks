import time

from PySide6.QtCore import QCoreApplication

from workers.base_worker import JobContext, JobResult, OperationCancelled
from workers.processing_worker import JobManager


def _pump(qapp, manager, timeout=5.0):
    end = time.time() + timeout
    while manager.active_count and time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    manager.wait_for_done(2000)
    QCoreApplication.processEvents()


def test_success_failure_and_cancel_are_recorded(qapp, ctx):
    mgr = JobManager(ctx.history)
    events = []
    mgr.job_finished.connect(lambda j, op, r: events.append(("ok", op, r)))
    mgr.job_failed.connect(lambda j, op, m: events.append(("fail", op, m)))
    mgr.job_cancelled.connect(lambda j, op: events.append(("cancel", op)))
    progress = []
    mgr.job_progress.connect(lambda j, p, m: progress.append(p))

    def good(ctx_):
        ctx_.progress(50, "half")
        return JobResult(records=42, output_files=["x.xlsx"])

    def bad(ctx_):
        raise ValueError("bad input")

    def slow(ctx_):
        for _ in range(500):
            ctx_.check_cancelled()
            time.sleep(0.01)

    mgr.submit("split_excel", good, input_files=["in.xlsx"])
    mgr.submit("merge_excel", bad)
    job = mgr.submit("compare_excel", slow)
    time.sleep(0.1)
    mgr.cancel(job)
    _pump(qapp, mgr)

    kinds = sorted(e[0] for e in events)
    assert kinds == ["cancel", "fail", "ok"]
    assert any(e[0] == "fail" and e[2] == "bad input" for e in events)
    assert 50 in progress
    stats = ctx.history.stats()
    assert stats["total_jobs"] == 3 and stats["success_jobs"] == 1 and stats["failed_jobs"] == 1
    assert stats["records"] == 42
    statuses = {j.operation: j.status for j in ctx.history.recent_jobs()}
    assert statuses == {"split_excel": "success", "merge_excel": "failed", "compare_excel": "cancelled"}


def test_job_context_cancel():
    c = JobContext()
    c.check_cancelled()
    c.cancel()
    try:
        c.check_cancelled()
        raise AssertionError("expected OperationCancelled")
    except OperationCancelled:
        pass
