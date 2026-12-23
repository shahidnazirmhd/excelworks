"""Automation: saved jobs and their schedules (Qt-free).

A JOB is "run this saved batch (one operation's saved settings) or this saved workflow on these files and write the
results to that folder". Files come from a folder (with patterns; optionally only files not processed before) or from a
fixed list. A SCHEDULE says when a job runs on its own: once, every N minutes, daily, or on chosen weekdays. Schedules
only fire while ExcelWorks is open.

This module holds the pure logic: schedule arithmetic, file discovery and running a job through the batch or workflow
engine. Storage is in services/automation_service.py and the background queue in workers/automation_runner.py.
Originals are never changed: the engines write new files.
"""
from __future__ import annotations

import datetime as dt
import fnmatch
import logging
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Callable

from core import batch_engine as be
from core import workflow_engine as we
from core.job import JobContext

log = logging.getLogger(__name__)

KINDS = {"batch": "Batch (saved settings of one operation)", "workflow": "Saved workflow"}
SCHEDULE_TYPES = {"manual": "Manual only", "once": "Once", "interval": "Every N minutes", "daily": "Every day",
                  "weekly": "On chosen weekdays"}
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DEFAULT_PATTERNS = "*.xlsx;*.xlsm;*.xls;*.csv;*.tsv;*.txt"
MAX_FILES = 1000
MIN_INTERVAL, MAX_INTERVAL = 1, 10080
MISSED_AFTER = dt.timedelta(minutes=15)


class AutomationConfigError(ValueError):
    """A job or schedule cannot be used. The message is written for end users."""


class AutomationError(Exception):
    """A run failed. The message is written for end users."""


# --------------------------------------------------------------------------- schedule
@dataclass
class Schedule:
    type: str = "manual"
    at: str = ""                    # once: 'YYYY-MM-DD HH:MM'
    every_minutes: int = 60         # interval
    time: str = "08:00"             # daily / weekly 'HH:MM'
    days: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4])      # weekly: 0 = Monday
    catch_up: bool = False          # run once when a run was missed while ExcelWorks was closed

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "Schedule":
        known = {f.name for f in fields(cls)}
        try:
            s = cls(**{k: v for k, v in (data or {}).items() if k in known})
        except TypeError as exc:
            raise AutomationConfigError("The saved schedule is damaged. Set it again.") from exc
        return s

    # -- validation
    def validate(self) -> None:
        if self.type not in SCHEDULE_TYPES:
            raise AutomationConfigError("Choose how often the job runs.")
        if self.type == "once":
            if _parse_dt(self.at) is None:
                raise AutomationConfigError("Enter the date and time as YYYY-MM-DD HH:MM, for example 2026-12-31 18:30.")
        elif self.type == "interval":
            if not isinstance(self.every_minutes, int) or not MIN_INTERVAL <= self.every_minutes <= MAX_INTERVAL:
                raise AutomationConfigError(f"Repeat every {MIN_INTERVAL} to {MAX_INTERVAL} minutes.")
        elif self.type in ("daily", "weekly"):
            if _parse_time(self.time) is None:
                raise AutomationConfigError("Enter the time as HH:MM, for example 08:30.")
            if self.type == "weekly":
                if not self.days or any((not isinstance(d, int)) or not 0 <= d <= 6 for d in self.days):
                    raise AutomationConfigError("Choose at least one weekday.")

    # -- arithmetic
    def next_run(self, after: dt.datetime) -> dt.datetime | None:
        """First run time strictly after `after` (naive local time); None when there is none."""
        self.validate()
        if self.type == "manual":
            return None
        if self.type == "once":
            when = _parse_dt(self.at)
            return when if when and when > after else None
        if self.type == "interval":
            return (after + dt.timedelta(minutes=self.every_minutes)).replace(second=0, microsecond=0) \
                if self.every_minutes >= 1 else None
        hh, mm = _parse_time(self.time)
        allowed = set(range(7)) if self.type == "daily" else set(self.days)
        for offset in range(0, 8):
            day = (after + dt.timedelta(days=offset)).date()
            cand = dt.datetime.combine(day, dt.time(hh, mm))
            if cand > after and cand.weekday() in allowed:
                return cand
        return None

    def describe(self) -> str:
        try:
            self.validate()
        except AutomationConfigError:
            return "Invalid schedule"
        if self.type == "manual":
            return "Manual only"
        if self.type == "once":
            return f"Once, {self.at}"
        if self.type == "interval":
            n = self.every_minutes
            if n % 1440 == 0:
                return "Every day" if n == 1440 else f"Every {n // 1440} days"
            if n % 60 == 0:
                return "Every hour" if n == 60 else f"Every {n // 60} hours"
            return f"Every {n} minutes"
        if self.type == "daily":
            return f"Every day at {self.time}"
        days = sorted(set(self.days))
        names = "Mon–Fri" if days == [0, 1, 2, 3, 4] else ", ".join(WEEKDAYS[d] for d in days)
        return f"{names} at {self.time}"


def _parse_dt(text: str) -> dt.datetime | None:
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime((text or "").strip(), fmt)
        except ValueError:
            continue
    return None


def _parse_time(text: str) -> tuple[int, int] | None:
    try:
        t = dt.datetime.strptime((text or "").strip(), "%H:%M")
    except ValueError:
        return None
    return t.hour, t.minute


def iso(when: dt.datetime | None) -> str | None:
    return when.isoformat(timespec="seconds") if when else None


def from_iso(text: str | None) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


# --------------------------------------------------------------------------- job definition
@dataclass
class JobSpec:
    kind: str = "batch"                         # batch | workflow
    operation: str = ""                         # batch: operation id
    template: str = ""                          # batch: name of the saved settings
    workflow: str = ""                          # workflow: name of the saved workflow
    input_mode: str = "folder"                  # folder | files
    folder: str = ""
    recursive: bool = False
    patterns: str = DEFAULT_PATTERNS
    files: list[str] = field(default_factory=list)
    only_new: bool = True                       # folder mode: skip files already processed (same size and date)
    min_age_seconds: int = 10                   # folder mode: skip files changed in the last N seconds (still being saved)
    output_dir: str = ""
    sheet: str = ""
    output_format: str = ""                     # batch: "" = as saved; workflow: "" = xlsx
    overwrite: str = "rename"
    on_error: str = "continue"
    write_report: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "JobSpec":
        known = {f.name for f in fields(cls)}
        try:
            return cls(**{k: v for k, v in (data or {}).items() if k in known})
        except TypeError as exc:
            raise AutomationConfigError("The saved job is damaged. Edit and save it again.") from exc

    @property
    def what(self) -> str:
        if self.kind == "workflow":
            return f"Workflow: {self.workflow}"
        label = be.OPERATIONS[self.operation].label if self.operation in be.OPERATIONS else self.operation
        return f"{label}: {self.template}"

    @property
    def source_text(self) -> str:
        if self.input_mode == "files":
            return f"{len(self.files)} chosen file(s)"
        return f"{self.folder} ({self.patterns})"


def split_patterns(text: str) -> list[str]:
    return [p for p in (x.strip() for x in (text or "").replace(",", ";").replace(" ", ";").split(";")) if p]


def validate_spec(spec: JobSpec) -> None:
    if spec.kind not in KINDS:
        raise AutomationConfigError("Choose what the job runs: saved batch settings or a saved workflow.")
    if spec.kind == "batch":
        if spec.operation not in be.OPERATIONS:
            raise AutomationConfigError("Choose the operation of the batch.")
        if not spec.template.strip():
            raise AutomationConfigError("Choose the saved settings to apply. Save them first with 'Save these settings' "
                                        "on the operation screen.")
    elif not spec.workflow.strip():
        raise AutomationConfigError("Choose a saved workflow. Build one in the Workflow Builder first.")
    if spec.input_mode not in ("folder", "files"):
        raise AutomationConfigError("Choose where the files come from: a folder or a list of files.")
    if spec.input_mode == "folder":
        if not spec.folder.strip():
            raise AutomationConfigError("Choose the input folder.")
        pats = split_patterns(spec.patterns)
        if not pats:
            raise AutomationConfigError("Enter at least one file pattern, for example *.xlsx")
        if any("/" in p or "\\" in p for p in pats):
            raise AutomationConfigError("File patterns match file names only. Use the folder box for the path.")
    elif not spec.files:
        raise AutomationConfigError("Add at least one file.")
    elif len(spec.files) > MAX_FILES:
        raise AutomationConfigError(f"A job can have at most {MAX_FILES} files. Use a folder instead.")
    if not spec.output_dir.strip():
        raise AutomationConfigError("Choose the output folder.")
    if spec.overwrite not in ("rename", "overwrite", "error"):
        raise AutomationConfigError("The overwrite option must be rename, overwrite or error.")
    if spec.on_error not in ("continue", "stop"):
        raise AutomationConfigError("On a problem: continue or stop.")
    if spec.output_format not in ("", "xlsx", "csv", "tsv", "txt"):
        raise AutomationConfigError("Output format: leave blank or use xlsx, csv, tsv or txt.")
    if not isinstance(spec.min_age_seconds, int) or not 0 <= spec.min_age_seconds <= 86400:
        raise AutomationConfigError("'Skip files changed in the last' must be between 0 and 86400 seconds.")
    if spec.input_mode == "folder" and Path(spec.output_dir).expanduser().resolve() == Path(spec.folder).expanduser().resolve():
        raise AutomationConfigError("The output folder must be different from the input folder, otherwise results would "
                                    "be picked up as new input.")


def validate_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise AutomationConfigError("Give the job a name.")
    if len(name) > 120:
        raise AutomationConfigError("Job names are limited to 120 characters.")
    return name


# --------------------------------------------------------------------------- files
def _stamp(path: Path) -> tuple[int, int]:
    st = path.stat()
    return st.st_size, int(st.st_mtime)


def resolve_files(spec: JobSpec, seen: dict[str, tuple[int, int]] | None = None,
                  now: dt.datetime | None = None) -> list[Path]:
    """The files this run would process, in a stable order. Missing files of a fixed list are kept so the batch can
    report them; folder mode never returns temp files (~$...), hidden files, the output folder's content or files that
    are still being written."""
    seen = seen or {}
    if spec.input_mode == "files":
        found = [Path(f) for f in spec.files]
    else:
        folder = Path(spec.folder).expanduser()
        if not folder.is_dir():
            raise AutomationError("The input folder was not found or is not available right now.")
        out = Path(spec.output_dir).expanduser().resolve()
        pats = [p.lower() for p in split_patterns(spec.patterns)]
        now_ts = (now or dt.datetime.now()).timestamp()
        found = []
        it = folder.rglob("*") if spec.recursive else folder.glob("*")
        for p in it:
            name = p.name
            if name.startswith("~$") or name.startswith("."):
                continue
            if not any(fnmatch.fnmatch(name.lower(), pat) for pat in pats):
                continue
            try:
                if not p.is_file() or out in p.resolve().parents:
                    continue
                if spec.min_age_seconds and now_ts - p.stat().st_mtime < spec.min_age_seconds:
                    continue
            except OSError:
                continue
            found.append(p)
            if len(found) > MAX_FILES:
                raise AutomationError(f"The folder has more than {MAX_FILES} matching files. Use a narrower pattern.")
    if spec.only_new:
        keep = []
        for p in found:
            try:
                if seen.get(str(p)) == _stamp(p):
                    continue
            except OSError:
                pass                     # unreadable/missing: let the engine report it
            keep.append(p)
        found = keep
    return sorted(found, key=lambda p: str(p).lower())


# --------------------------------------------------------------------------- run
@dataclass
class RunOutcome:
    status: str                                   # success | partial | skipped | checked
    total: int = 0
    done: int = 0                                 # files that were processed without a problem
    failed: int = 0
    summary: str = ""
    outputs: list[str] = field(default_factory=list)
    report: str = ""
    warnings: list[str] = field(default_factory=list)
    processed: list[tuple[str, int, int]] = field(default_factory=list)       # (path, size, mtime) to remember


Lookup = Callable[[str, str], "dict | None"]


def _processed(paths: list[str]) -> list[tuple[str, int, int]]:
    out = []
    for p in paths:
        try:
            out.append((p, *_stamp(Path(p))))
        except OSError:
            continue
    return out


def run_job(ctx: JobContext, spec: JobSpec, lookup: Lookup, seen: dict[str, tuple[int, int]] | None = None,
            dry_run: bool = False, now: dt.datetime | None = None) -> RunOutcome:
    """Run (or only check, with dry_run) one job. `lookup(kind, name)` returns the saved settings/workflow config."""
    validate_spec(spec)
    files = resolve_files(spec, seen, now)
    if not files:
        msg = "No new files to process." if spec.only_new else "No matching files found."
        return RunOutcome("skipped", summary=msg)
    try:
        if spec.kind == "batch":
            return _run_batch(ctx, spec, files, lookup, dry_run)
        return _run_workflow(ctx, spec, files, lookup, dry_run)
    except (be.BatchConfigError, be.BatchError, we.WorkflowConfigError, we.WorkflowError) as exc:
        raise AutomationError(str(exc)) from exc


def _run_batch(ctx, spec: JobSpec, files: list[Path], lookup: Lookup, dry_run: bool) -> RunOutcome:
    settings = lookup(spec.operation, spec.template)
    if not settings:
        raise AutomationError(f"The saved settings '{spec.template}' no longer exist. Edit the job and choose again.")
    opts = be.BatchOptions(operation=spec.operation, settings=dict(settings), template=spec.template, sheet=spec.sheet,
                           output_format=spec.output_format, output_dir=spec.output_dir, overwrite=spec.overwrite,
                           on_error=spec.on_error, write_report=spec.write_report)
    plan = be.plan_batch(files, opts, ctx)
    if dry_run:
        return RunOutcome("checked", total=len(files), summary=f"Check only, nothing written. {plan.summary}",
                          warnings=list(plan.warnings))
    res = be.execute_batch(ctx, plan)
    data = res.data
    ok = [f.source for f in data.files if f.status in ("Done", "Skipped") and not f.message.startswith("Not processed")]
    failed = data.failed
    return RunOutcome("partial" if failed else "success", total=len(data.files), done=len(ok), failed=failed,
                      summary=res.summary, outputs=list(res.output_files), report=data.report,
                      warnings=list(data.warnings), processed=_processed(ok))


def _run_workflow(ctx, spec: JobSpec, files: list[Path], lookup: Lookup, dry_run: bool) -> RunOutcome:
    config = lookup("workflow", spec.workflow)
    if not config:
        raise AutomationError(f"The workflow '{spec.workflow}' no longer exists. Edit the job and choose again.")
    wf = we.Workflow.from_config(spec.workflow, config)
    opts = we.RunOptions(output_dir=spec.output_dir, overwrite=spec.overwrite, sheet=spec.sheet,
                         output_format=spec.output_format or "xlsx", on_error=spec.on_error,
                         write_report=spec.write_report)
    plan = we.plan_workflow(files, wf, opts, ctx)
    if dry_run:
        return RunOutcome("checked", total=len(files), summary=f"Check only, nothing written. {plan.summary}",
                          warnings=list(plan.warnings))
    res = we.execute_workflow(ctx, plan)
    data = res.data
    ok = [f.source for f in data.files if f.status in ("Done", "Unchanged", "Stopped")
          and not f.message.startswith("Not processed")]
    failed = data.count("Failed")
    return RunOutcome("partial" if failed else "success", total=len(data.files), done=len(ok), failed=failed,
                      summary=res.summary, outputs=list(res.output_files), report=data.report,
                      warnings=list(data.warnings), processed=_processed(ok))
