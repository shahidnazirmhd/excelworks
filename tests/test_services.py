import pytest

from app.constants import STATUS_FAILED, STATUS_SUCCESS


def test_settings_defaults_and_persistence(ctx):
    assert ctx.settings.get("theme") == "light"
    ctx.settings.set("theme", "dark")
    ctx.settings.set("recent_files_limit", 12)
    assert ctx.settings.get("theme") == "dark"
    assert ctx.settings.all()["recent_files_limit"] == 12
    assert ctx.settings.output_dir()


def test_job_lifecycle_writes_history_and_audit(ctx):
    h = ctx.history
    job = h.start_job("split_excel", ["a.xlsx", "b.xlsx"], {"rows": 100})
    h.finish_job(job, STATUS_SUCCESS, 1500, records=2000, output_files=["o1.xlsx"], summary="ok")
    job2 = h.start_job("merge_excel", ["c.xlsx"])
    h.finish_job(job2, STATUS_FAILED, 10, error="corrupt file")

    stats = h.stats()
    assert stats["total_jobs"] == 2 and stats["success_jobs"] == 1 and stats["failed_jobs"] == 1
    assert stats["success_rate"] == 50.0
    assert stats["records"] == 2000 and stats["files_processed"] == 3
    jobs = h.recent_jobs()
    assert {j.operation for j in jobs} == {"split_excel", "merge_excel"}
    assert next(j for j in jobs if j.operation == "split_excel").output_files == ["o1.xlsx"]
    audit = h.audit_entries()
    assert len(audit) == 2 and any(a["error_details"] == "corrupt file" for a in audit)
    assert h.operation_breakdown()[0][1] == 1


def test_clear_history_keeps_audit(ctx):
    j = ctx.history.start_job("x")
    ctx.history.finish_job(j, STATUS_SUCCESS, 1)
    ctx.history.clear_history()
    assert ctx.history.stats()["total_jobs"] == 0
    assert len(ctx.history.audit_entries()) == 1


def test_recent_files_dedupe_and_limit(ctx, tmp_path):
    ctx.history.recent_limit = 3
    files = []
    for i in range(5):
        f = tmp_path / f"f{i}.csv"
        f.write_text("a,b\n1,2\n")
        files.append(f)
        ctx.history.add_recent_file(f)
    ctx.history.add_recent_file(files[4])
    recent = ctx.history.recent_files()
    assert len(recent) == 3
    assert recent[0].path == str(files[4]) and recent[0].open_count == 2
    assert recent[0].file_type == "csv" and recent[0].size_bytes > 0


def test_favorites(ctx):
    h = ctx.history
    h.add_favorite("operation", "split_excel", "Split Excel")
    h.add_favorite("operation", "split_excel", "Split Excel")  # duplicate ignored
    assert len(h.favorites()) == 1 and h.is_favorite("operation", "split_excel")
    h.remove_favorite("operation", "split_excel")
    assert h.favorites() == []


def test_templates_crud_all_kinds(ctx):
    t = ctx.templates
    for kind in ("mapping", "validation", "reconciliation", "workflow", "split", "merge"):
        t.save(kind, "T1", {"a": 1}, "desc")
        rec = t.get(kind, "T1")
        assert rec and rec.config == {"a": 1} and rec.description == "desc"
        t.save(kind, "T1", {"a": 2})
        assert t.get(kind, "T1", mark_used=False).config == {"a": 2}
        assert len(t.list(kind)) == 1
    assert len(t.recently_used()) == 6
    t.delete("split", "T1")
    assert t.get("split", "T1") is None


def test_template_overwrite_protection_and_validation(ctx):
    ctx.templates.save("mapping", "M", {})
    with pytest.raises(ValueError):
        ctx.templates.save("mapping", "M", {}, overwrite=False)
    with pytest.raises(ValueError):
        ctx.templates.save("mapping", "   ", {})
