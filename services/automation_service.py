"""Storage for automation: saved jobs, schedules, the run history and the files each job has already processed."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from dataclasses import dataclass, field

from core import automation_engine as ae
from database.db_manager import DatabaseError, DatabaseManager, utc_now


@dataclass
class AutomationJob:
    id: int
    name: str
    kind: str
    spec: ae.JobSpec
    schedule: ae.Schedule
    enabled: bool
    next_run_at: str | None
    last_run_at: str | None
    last_status: str
    last_summary: str
    created_at: str
    updated_at: str

    @property
    def scheduled(self) -> bool:
        return self.enabled and self.schedule.type != "manual"


@dataclass
class RunRecord:
    id: int
    job_id: int | None
    job_name: str
    kind: str
    trigger: str
    started_at: str
    finished_at: str | None
    status: str
    files_total: int
    files_done: int
    files_failed: int
    summary: str
    report_path: str
    error: str | None


class AutomationService:
    def __init__(self, db: DatabaseManager):
        self.db = db

    # ------------------------------------------------------------------ jobs
    @staticmethod
    def _job(r: sqlite3.Row) -> AutomationJob:
        try:
            spec = ae.JobSpec.from_dict(json.loads(r["spec_json"]))
        except (ValueError, ae.AutomationConfigError):
            spec = ae.JobSpec(kind=r["kind"])
        try:
            sched = ae.Schedule.from_dict(json.loads(r["schedule_json"] or "{}"))
        except (ValueError, ae.AutomationConfigError):
            sched = ae.Schedule()
        return AutomationJob(r["id"], r["name"], r["kind"], spec, sched, bool(r["enabled"]), r["next_run_at"],
                             r["last_run_at"], r["last_status"], r["last_summary"], r["created_at"], r["updated_at"])

    def list_jobs(self) -> list[AutomationJob]:
        return [self._job(r) for r in self.db.query("SELECT * FROM automation_jobs ORDER BY name COLLATE NOCASE")]

    def get(self, job_id: int) -> AutomationJob | None:
        r = self.db.query_one("SELECT * FROM automation_jobs WHERE id=?", (job_id,))
        return self._job(r) if r else None

    def get_by_name(self, name: str) -> AutomationJob | None:
        r = self.db.query_one("SELECT * FROM automation_jobs WHERE name=? COLLATE NOCASE", (name.strip(),))
        return self._job(r) if r else None

    def save_job(self, name: str, spec: ae.JobSpec, job_id: int | None = None) -> int:
        """Create a job, or update the one with `job_id`. The schedule of an existing job is kept."""
        name = ae.validate_name(name)
        ae.validate_spec(spec)
        clash = self.get_by_name(name)
        if clash and clash.id != job_id:
            raise ae.AutomationConfigError(f"A job named '{name}' already exists.")
        now, payload = utc_now(), json.dumps(spec.to_dict())
        try:
            with self.db.transaction() as conn:
                if job_id is None:
                    cur = conn.execute(
                        "INSERT INTO automation_jobs(name, kind, spec_json, created_at, updated_at) VALUES (?,?,?,?,?)",
                        (name, spec.kind, payload, now, now))
                    return int(cur.lastrowid)
                conn.execute("UPDATE automation_jobs SET name=?, kind=?, spec_json=?, updated_at=? WHERE id=?",
                             (name, spec.kind, payload, now, job_id))
                conn.execute("UPDATE automation_runs SET job_name=? WHERE job_id=?", (name, job_id))
                return job_id
        except DatabaseError as exc:
            raise ae.AutomationConfigError(str(exc)) from exc

    def duplicate(self, job_id: int) -> int:
        job = self.get(job_id)
        if job is None:
            raise ae.AutomationConfigError("That job no longer exists.")
        n, base = 2, f"{job.name} copy"
        name = base
        while self.get_by_name(name):
            name, n = f"{base} {n}", n + 1
        return self.save_job(name, job.spec)

    def delete_job(self, job_id: int) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM automation_jobs WHERE id=?", (job_id,))
            conn.execute("DELETE FROM automation_seen WHERE job_id=?", (job_id,))
            conn.execute("UPDATE automation_runs SET job_id=NULL WHERE job_id=?", (job_id,))      # history stays

    # ------------------------------------------------------------------ schedule
    def set_schedule(self, job_id: int, schedule: ae.Schedule, enabled: bool, now: dt.datetime | None = None) -> str | None:
        """Store the schedule; returns the next run time (ISO) or None."""
        schedule.validate()
        now = now or dt.datetime.now()
        nxt = schedule.next_run(now) if enabled else None
        if enabled and schedule.type != "manual" and nxt is None:
            raise ae.AutomationConfigError("That time has already passed. Choose a time in the future.")
        self.db.execute("UPDATE automation_jobs SET schedule_json=?, enabled=?, next_run_at=?, updated_at=? WHERE id=?",
                        (json.dumps(schedule.to_dict()), int(bool(enabled and schedule.type != "manual")),
                         ae.iso(nxt), utc_now(), job_id))
        return ae.iso(nxt)

    def advance_schedule(self, job_id: int, now: dt.datetime | None = None) -> None:
        """Move next_run_at past `now`; a 'once' schedule switches itself off."""
        job = self.get(job_id)
        if job is None:
            return
        now = now or dt.datetime.now()
        nxt = job.schedule.next_run(now) if job.enabled else None
        self.db.execute("UPDATE automation_jobs SET next_run_at=?, enabled=? WHERE id=?",
                        (ae.iso(nxt), int(job.enabled and nxt is not None), job_id))

    def due_jobs(self, now: dt.datetime | None = None) -> list[AutomationJob]:
        now = now or dt.datetime.now()
        rows = self.db.query("SELECT * FROM automation_jobs WHERE enabled=1 AND next_run_at IS NOT NULL "
                             "AND next_run_at<=? ORDER BY next_run_at", (ae.iso(now),))
        return [self._job(r) for r in rows]

    # ------------------------------------------------------------------ runs
    def record_run(self, job_id: int | None, job_name: str, kind: str, trigger: str, status: str,
                   started_at: str, *, files_total: int = 0, files_done: int = 0, files_failed: int = 0,
                   summary: str = "", report_path: str = "", error: str | None = None,
                   now: dt.datetime | None = None) -> int:
        """Store one run. Real runs (not checks) also update the job's 'last run'; scheduled runs move the schedule on."""
        finished = utc_now()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO automation_runs(job_id, job_name, kind, trigger, started_at, finished_at, status, "
                "files_total, files_done, files_failed, summary, report_path, error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, job_name, kind, trigger, started_at, finished, status, files_total, files_done, files_failed,
                 summary, report_path, error))
            run_id = int(cur.lastrowid)
            if job_id is not None and trigger != "check":
                conn.execute("UPDATE automation_jobs SET last_run_at=?, last_status=?, last_summary=? WHERE id=?",
                             (finished, status, (summary or error or "")[:500], job_id))
        if job_id is not None and trigger in ("scheduled", "missed"):
            self.advance_schedule(job_id, now)
        return run_id

    @staticmethod
    def _run(r: sqlite3.Row) -> RunRecord:
        return RunRecord(r["id"], r["job_id"], r["job_name"], r["kind"], r["trigger"], r["started_at"], r["finished_at"],
                         r["status"], r["files_total"], r["files_done"], r["files_failed"], r["summary"],
                         r["report_path"], r["error"])

    def runs(self, job_id: int | None = None, status: str = "", trigger: str = "", search: str = "",
             limit: int = 500) -> list[RunRecord]:
        where, params = [], []
        if job_id is not None:
            where.append("job_id=?")
            params.append(job_id)
        if status:
            where.append("status=?")
            params.append(status)
        if trigger == "scheduled":
            where.append("trigger IN ('scheduled','missed')")
        elif trigger:
            where.append("trigger=?")
            params.append(trigger)
        if search.strip():
            where.append("(job_name LIKE ? OR summary LIKE ? OR error LIKE ?)")
            params += [f"%{search.strip()}%"] * 3
        sql = "SELECT * FROM automation_runs" + (" WHERE " + " AND ".join(where) if where else "") + \
              " ORDER BY id DESC LIMIT ?"
        return [self._run(r) for r in self.db.query(sql, (*params, int(limit)))]

    def clear_runs(self) -> int:
        with self.db.transaction() as conn:
            return conn.execute("DELETE FROM automation_runs").rowcount

    # ------------------------------------------------------------------ processed files
    def seen(self, job_id: int) -> dict[str, tuple[int, int]]:
        return {r["path"]: (r["size"], r["mtime"]) for r in
                self.db.query("SELECT path, size, mtime FROM automation_seen WHERE job_id=?", (job_id,))}

    def mark_seen(self, job_id: int, items: list[tuple[str, int, int]]) -> None:
        if not items:
            return
        now = utc_now()
        with self.db.transaction() as conn:
            conn.executemany(
                "INSERT INTO automation_seen(job_id, path, size, mtime, seen_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(job_id, path) DO UPDATE SET size=excluded.size, mtime=excluded.mtime, seen_at=excluded.seen_at",
                [(job_id, p, s, m, now) for p, s, m in items])

    def clear_seen(self, job_id: int) -> int:
        with self.db.transaction() as conn:
            return conn.execute("DELETE FROM automation_seen WHERE job_id=?", (job_id,)).rowcount
