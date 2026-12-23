import json
from datetime import date

import polars as pl
import pytest

from core import audit_report_engine as ar
from core import excel_reader as rd
from tests.test_part_i_views import win  # noqa: F401

TODAY = date(2026, 12, 21)


def entry(ts, op, status="success", records=0, ms=1000, ins=(), outs=(), summary="", error=None):
    return {"timestamp": ts, "operation": op, "status": status, "records": records, "duration_ms": ms,
            "input_files": json.dumps(list(ins)), "output_files": json.dumps(list(outs)), "summary": summary,
            "error_details": error}


ENTRIES = [
    entry("2026-12-21T09:00:00+04:00", "data_validation", records=100, ms=2000, ins=["C:\\data\\a.xlsx"],
          outs=["C:\\out\\a_validated.xlsx"], summary="3 problem(s) in 100 row(s)"),
    entry("2026-12-20T10:00:00+04:00", "data_validation", "failed", ms=500, ins=["/x/b.xlsx"], error="Column 'id' not found"),
    entry("2026-12-20T11:00:00+04:00", "data_validation", "failed", ms=700, ins=["/x/c.xlsx"], error="Column 'id' not found"),
    entry("2026-12-19T08:00:00+04:00", "reconciliation", records=50, ms=4000, ins=["/x/1.xlsx", "/x/2.xlsx"],
          summary="48 matched, 2 unmatched"),
    entry("2026-12-01T08:00:00+04:00", "remove_duplicates", records=10, summary="4 duplicate row(s)"),
    entry("2026-11-15T08:00:00+04:00", "data_cleaning", "cancelled", ms=100),
    entry("2026-11-15T09:00:00+04:00", "master_data", records=20, summary="2 not in master list"),
]


def build(kind, **kw):
    return ar.build_report(kind, ENTRIES, ar.AuditFilter(**kw), today=TODAY)


def test_summary_report_figures():
    r = build("summary")
    k = dict(r.kpis)
    assert k["Runs"] == "7" and k["Succeeded"] == "4" and k["Failed"] == "2" and k["Cancelled"] == "1"
    assert k["Success rate"] == "57.1%" and k["Records processed"] == "180" and k["Files read"] == "5"
    assert k["Files created"] == "1" and k["Total time"] == "9.3 s"
    t = r.table
    row = t.filter(pl.col("Operation") == "Data Validation").row(0, named=True)
    assert row["Runs"] == 3 and row["Failed"] == 2 and row["Succeeded"] == 1 and row["Average seconds"] == 2.0
    assert t["Operation"][0] == "Data Validation"                              # most runs first
    assert r.extra["By day"]["Date"].to_list()[:2] == ["2026-12-21", "2026-12-20"]
    assert r.extra["By day"].filter(pl.col("Date") == "2026-12-20")["Failed"][0] == 2


def test_periods_and_custom_dates():
    assert dict(build("summary", period="today").kpis)["Runs"] == "1"
    assert dict(build("summary", period="7d").kpis)["Runs"] == "4"              # 15th-21st
    assert dict(build("summary", period="30d").kpis)["Runs"] == "5"
    assert dict(build("summary", period="month").kpis)["Runs"] == "5"           # Dec 1 - Dec 21
    r = build("audit", period="custom", date_from="2026-11-01", date_to="2026-11-30")
    assert r.table.height == 2
    assert build("audit", period="custom", date_from="2026-12-20").table.height == 3
    for f, msg in [(dict(period="custom", date_from="21/12/2026"), "YYYY-MM-DD"),
                   (dict(period="custom", date_from="2026-12-02", date_to="2026-12-01"), "after"),
                   (dict(period="decade"), "Unknown period"), (dict(status="weird"), "Status must")]:
        with pytest.raises(ar.AuditReportError, match=msg):
            build("audit", **f)
    with pytest.raises(ar.AuditReportError, match="Unknown report"):
        build("nope")


def test_filters_operation_status_search():
    assert build("audit", operation="data_validation").table.height == 3
    assert build("audit", status="failed").table.height == 2
    assert build("audit", search="UNMATCHED").table["Operation"].to_list() == ["Reconciliation"]
    assert build("audit", search="b.xlsx").table.height == 1                    # file name
    assert build("audit", search="not found").table.height == 2                 # error text
    assert build("audit", operation="master_data", status="failed").table.height == 0


def test_category_reports():
    q = build("quality")
    assert sorted(q.table["Operation"].unique().to_list()) == ["Data Cleaning", "Data Validation", "Master Data",
                                                              "Remove Duplicates"]
    v = build("validation")
    assert v.table.height == 4 and "3 problem(s) in 100 row(s)" in v.table["Summary"].to_list()
    assert build("reconciliation").table["Summary"].to_list() == ["48 matched, 2 unmatched"]
    d = build("duplicates")
    assert d.table.height == 1 and d.table["Summary"][0] == "4 duplicate row(s)" and "By operation" in d.extra
    assert any("recorded before this version" in n for n in d.notes)


def test_errors_report_groups_messages():
    r = build("errors")
    assert r.table.height == 1 and r.table.row(0, named=True) == {
        "Operation": "Data Validation", "Times": 2, "Last seen": "2026-12-20 11:00:00", "Message": "Column 'id' not found"}
    assert r.extra["All failures"].height == 2


def test_file_names_vs_paths_and_empty_report():
    names = build("audit", operation="data_validation", status="success").table
    assert names["Input files"][0] == "a.xlsx" and names["Output files"][0] == "a_validated.xlsx"
    full = build("audit", operation="data_validation", status="success", include_paths=True).table
    assert full["Input files"][0] == "C:\\data\\a.xlsx"
    empty = build("audit", search="zzz")
    assert empty.table.height == 0 and empty.notes[0].startswith("No operations match")
    assert dict(empty.kpis)["Success rate"] == "–"
    none = ar.build_report("summary", [], today=TODAY)
    assert none.table.height == 0 and dict(none.kpis)["Runs"] == "0"
    odd = ar.build_report("audit", [{"timestamp": None, "operation": "x", "status": None, "input_files": "not json"}])
    assert odd.table.height == 1 and odd.table["Input files"][0] == ""


def test_export_xlsx_and_csv(tmp_path):
    f = ar.AuditFilter(period="30d", status="failed")
    r = ar.build_report("errors", ENTRIES, f, today=TODAY)
    out = ar.export_report(r, tmp_path / "rep", "xlsx", f)
    assert out.name == "rep.xlsx"
    assert [s.name for s in rd.list_sheets(out)] == ["Report", "All failures", "Summary"]
    info = rd.read_table(out, "Summary")
    assert "Runs" in info["Item"].to_list() and "Filter: result" in info["Item"].to_list()
    assert rd.read_table(out, "Report")["Times"].to_list() == [2]
    csv = ar.export_report(build("validation"), tmp_path / "v.txt", "csv")
    assert csv.name == "v.csv" and csv.read_text(encoding="utf-8-sig").splitlines()[0].startswith("When,Operation")
    empty = ar.export_report(ar.build_report("audit", [], today=TODAY), tmp_path / "e.xlsx")
    assert rd.list_sheets(empty)[0].name == "Report"
    with pytest.raises(ar.AuditReportError, match="xlsx or csv"):
        ar.export_report(r, tmp_path / "x.pdf", "pdf")


# --------------------------------------------------------------------------- service + migration
def test_history_service_keeps_summary_and_survives_clear(ctx):
    h = ctx.history
    j = h.start_job("data_validation", ["/a.xlsx"], {})
    h.finish_job(j, "success", 1200, 10, ["/o.xlsx"], None, "2 problem(s)")
    h.finish_job(h.start_job("sort_data", ["/b.xlsx"]), "failed", 5, 0, [], "boom", "")
    rows = h.audit_rows()
    assert [r["operation"] for r in rows] == ["sort_data", "data_validation"]
    assert rows[1]["summary"] == "2 problem(s)" and rows[1]["job_id"] == j and rows[0]["error_details"] == "boom"
    h.clear_history()
    assert len(h.audit_rows()) == 2                                    # the audit trail is kept
    assert len(h.audit_rows(limit=1)) == 1


def test_migration_adds_columns_to_existing_database(tmp_path):
    import sqlite3
    from database.db_manager import DatabaseManager
    from database.migrations import m001_initial
    path = tmp_path / "old.db"
    db = DatabaseManager(path)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, name TEXT, applied_at TEXT)")
    m001_initial.upgrade(conn)
    conn.execute("INSERT INTO schema_migrations VALUES (1,'initial_schema','x')")
    conn.execute("INSERT INTO audit_logs(timestamp, operation, status) VALUES ('2026-01-01T00:00:00','sort_data','success')")
    conn.commit()
    conn.close()
    db.migrate() if hasattr(db, "migrate") else db.initialize()
    row = db.query("SELECT * FROM audit_logs")[0]
    assert row["summary"] == "" and row["job_id"] is None and row["operation"] == "sort_data"


# --------------------------------------------------------------------------- view
def seed(ctx):
    h = ctx.history
    for op, status, summary, err in [("data_validation", "success", "3 problem(s)", None),
                                      ("sort_data", "failed", "", "Column 'k' not found"),
                                      ("reconciliation", "success", "48 matched", None)]:
        h.finish_job(h.start_job(op, ["/x/in.xlsx"]), status, 1500, 10, ["/x/out.xlsx"], err, summary)


def test_view_registered_with_help(win):
    from app.help_content import HELP
    win.navigate("audit_reports")
    assert "audit_reports" in HELP and "audit_reports" in win._views


def test_view_reports_filters_and_export(win, tmp_path):
    seed(win.ctx)
    win.navigate("audit_reports")
    v = win._views["audit_reports"]
    v.refresh()
    assert v.kpi_cards["Runs"]._value.text() == "3" and v.kpi_cards["Failed"]._value.text() == "1"
    assert v.table.visible_count() == 3 and v.tabs.count() == 2      # one row per operation; tabs: Report, By day
    v.report_kind.setCurrentIndex(v.report_kind.findData("validation"))
    assert v.table.visible_count() == 1 and v.table.record_model.row_at(0)["Summary"] == "3 problem(s)"
    v.report_kind.setCurrentIndex(v.report_kind.findData("audit"))
    assert v.table.visible_count() == 3
    v.status.setCurrentIndex(v.status.findData("failed"))
    assert v.table.visible_count() == 1
    v.operation.setCurrentIndex(v.operation.findData("data_validation"))
    assert v.table.visible_count() == 0 and "No operations match" in v.message.text()
    v.operation.setCurrentIndex(0)
    v.status.setCurrentIndex(0)
    out = v.do_export(str(tmp_path / "audit.xlsx"), "xlsx")
    assert out and rd.read_table(out, "Report").height == 3
    csv = v.do_export(str(tmp_path / "audit.csv"), "csv")
    assert csv and csv.suffix == ".csv"


def test_view_bad_dates_show_message_and_block_export(win, tmp_path):
    seed(win.ctx)
    win.navigate("audit_reports")
    v = win._views["audit_reports"]
    v.refresh()
    assert not v.date_from.isEnabled()
    v.period.setCurrentIndex(v.period.findData("custom"))
    assert v.date_from.isEnabled()
    v.date_from.setText("tomorrow")
    v.rebuild()
    assert "YYYY-MM-DD" in v.message.text() and v.report is None and not v.export_xlsx_btn.isEnabled()
    assert v.do_export(str(tmp_path / "x.xlsx")) is None and not (tmp_path / "x.xlsx").exists()
    v.date_from.setText("2000-01-01")
    v.rebuild()
    assert v.report is not None and v.export_xlsx_btn.isEnabled()


def test_view_new_runs_appear_after_refresh(win):
    win.navigate("audit_reports")
    v = win._views["audit_reports"]
    assert v.kpi_cards["Runs"]._value.text() == "0"
    seed(win.ctx)
    v.refresh()
    assert v.kpi_cards["Runs"]._value.text() == "3" and v.operation.count() == 4
