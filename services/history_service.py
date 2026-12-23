"""Jobs, processing history, audit trail, recent files and favorites."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Sequence

from app.constants import STATUS_RUNNING
from database.db_manager import DatabaseManager, utc_now
from database.models import Favorite, JobRecord, RecentFile

log = logging.getLogger(__name__)


class HistoryService:
    def __init__(self, db: DatabaseManager, recent_limit: int = 30):
        self.db = db
        self.recent_limit = recent_limit

    # ------------------------------------------------------------------ jobs / audit
    def start_job(self, operation: str, input_files: Sequence[str] = (), config: dict | None = None) -> int:
        return self.db.execute(
            "INSERT INTO processing_jobs(operation, status, started_at, input_files, config_json) "
            "VALUES (?,?,?,?,?)",
            (operation, STATUS_RUNNING, utc_now(), json.dumps(list(map(str, input_files))),
             json.dumps(config or {}, default=str)),
        )

    def finish_job(self, job_id: int, status: str, duration_ms: int, records: int = 0,
                   output_files: Sequence[str] = (), error: str | None = None, summary: str = "") -> None:
        """Close a job and write the history summary row and the audit entry atomically."""
        finished = utc_now()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT operation, input_files FROM processing_jobs WHERE id=?", (job_id,)
            ).fetchone()
            if row is None:
                return
            outputs = json.dumps(list(map(str, output_files)))
            conn.execute(
                "UPDATE processing_jobs SET status=?, finished_at=?, duration_ms=?, records_processed=?, "
                "output_files=?, error=? WHERE id=?",
                (status, finished, duration_ms, records, outputs, error, job_id),
            )
            n_in = len(json.loads(row["input_files"] or "[]"))
            conn.execute(
                "INSERT INTO processing_history(job_id, operation, status, finished_at, duration_ms, "
                "records_processed, input_count, output_count, summary) VALUES (?,?,?,?,?,?,?,?,?)",
                (job_id, row["operation"], status, finished, duration_ms, records, n_in,
                 len(list(output_files)), summary),
            )
            conn.execute(
                "INSERT INTO audit_logs(timestamp, operation, status, input_files, output_files, "
                "duration_ms, records, error_details, summary, job_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (finished, row["operation"], status, row["input_files"], outputs, duration_ms, records, error,
                 summary or "", job_id),
            )

    def recent_jobs(self, limit: int = 100, operation: str | None = None) -> list[JobRecord]:
        sql = "SELECT * FROM processing_jobs"
        params: list[Any] = []
        if operation:
            sql += " WHERE operation=?"
            params.append(operation)
        sql += " ORDER BY started_at DESC, id DESC LIMIT ?"
        params.append(limit)
        return [JobRecord.from_row(r) for r in self.db.query(sql, params)]

    def audit_entries(self, limit: int = 500) -> list[dict]:
        rows = self.db.query("SELECT * FROM audit_logs ORDER BY timestamp DESC, id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def audit_rows(self, limit: int = 100000) -> list[dict]:
        """The audit trail, newest first. It is kept when the processing history is cleared."""
        rows = self.db.query("SELECT * FROM audit_logs ORDER BY timestamp DESC, id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        total = int(self.db.scalar("SELECT COUNT(*) FROM processing_history", default=0))
        ok = int(self.db.scalar("SELECT COUNT(*) FROM processing_history WHERE status='success'", default=0))
        return {
            "total_jobs": total,
            "success_jobs": ok,
            "failed_jobs": int(self.db.scalar(
                "SELECT COUNT(*) FROM processing_history WHERE status='failed'", default=0)),
            "success_rate": round(100 * ok / total, 1) if total else 0.0,
            "records": int(self.db.scalar("SELECT SUM(records_processed) FROM processing_history", default=0)),
            "files_processed": int(self.db.scalar("SELECT SUM(input_count) FROM processing_history", default=0)),
            "avg_duration_ms": int(self.db.scalar(
                "SELECT AVG(duration_ms) FROM processing_history WHERE status='success'", default=0)),
        }

    def operation_breakdown(self, limit: int = 6) -> list[tuple[str, int]]:
        rows = self.db.query(
            "SELECT operation, COUNT(*) AS n FROM processing_history GROUP BY operation "
            "ORDER BY n DESC LIMIT ?", (limit,))
        return [(r["operation"], r["n"]) for r in rows]

    # ------------------------------------------------------------------ recent files
    def add_recent_file(self, path: str | Path) -> None:
        p = Path(path)
        try:
            size = p.stat().st_size if p.exists() else 0
        except OSError:
            size = 0
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO recent_files(path, file_type, size_bytes, first_opened_at, last_opened_at) "
                "VALUES (?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET last_opened_at=excluded.last_opened_at, "
                "size_bytes=excluded.size_bytes, open_count=open_count+1",
                (str(p), p.suffix.lower().lstrip("."), size, now, now),
            )
            # Trim to the configured limit.
            conn.execute(
                "DELETE FROM recent_files WHERE id NOT IN "
                "(SELECT id FROM recent_files ORDER BY last_opened_at DESC, id DESC LIMIT ?)",
                (self.recent_limit,),
            )

    def recent_files(self, limit: int = 50) -> list[RecentFile]:
        rows = self.db.query("SELECT * FROM recent_files ORDER BY last_opened_at DESC, id DESC LIMIT ?", (limit,))
        return [RecentFile.from_row(r) for r in rows]

    def remove_recent_file(self, path: str) -> None:
        self.db.execute("DELETE FROM recent_files WHERE path=?", (path,))

    def clear_recent_files(self) -> None:
        self.db.execute("DELETE FROM recent_files")

    @staticmethod
    def file_exists(path: str) -> bool:
        return os.path.exists(path)

    # ------------------------------------------------------------------ favorites
    def add_favorite(self, kind: str, ref: str, label: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO favorites(kind, ref, label, created_at) VALUES (?,?,?,?)",
            (kind, ref, label, utc_now()),
        )

    def remove_favorite(self, kind: str, ref: str) -> None:
        self.db.execute("DELETE FROM favorites WHERE kind=? AND ref=?", (kind, ref))

    def is_favorite(self, kind: str, ref: str) -> bool:
        return self.db.query_one("SELECT 1 FROM favorites WHERE kind=? AND ref=?", (kind, ref)) is not None

    def favorites(self, kind: str | None = None) -> list[Favorite]:
        if kind:
            rows = self.db.query("SELECT * FROM favorites WHERE kind=? ORDER BY created_at DESC", (kind,))
        else:
            rows = self.db.query("SELECT * FROM favorites ORDER BY created_at DESC")
        return [Favorite(r["kind"], r["ref"], r["label"], r["created_at"]) for r in rows]

    # ------------------------------------------------------------------ maintenance
    def clear_history(self) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM processing_history")
            conn.execute("DELETE FROM processing_jobs")
