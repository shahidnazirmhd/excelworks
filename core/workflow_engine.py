"""Workflows: a saved chain of operations that is run again on new files.

A workflow is an ordered list of steps. Each step is one operation (Data Cleaning, Column Operations, Remove Duplicates,
Data Validation ...) together with the settings saved from that operation's screen. Running a workflow on a file:

    original file -> step 1 -> step 2 -> ... -> step N -> ONE new file in the output folder

The output of every step is the input of the next one, in a private temporary folder that is removed afterwards. The
original file is never changed, and only the final result is written to the output folder.

Rules while a file runs through the chain:
  * a step that finds nothing to change passes the data on unchanged (for example "remove duplicates" on clean data);
  * a step that leaves no rows (a filter that matches nothing, "valid rows only" with none valid) STOPS that file, and
    the reason is reported, because carrying on with nothing would hide a problem;
  * a step that fails (missing column, damaged file) stops that file; the other files are still processed
    (or the whole run stops at the first problem, if chosen);
  * a file in which no step changed anything gets no output ("Unchanged").

`plan_workflow` tests the whole chain on the first usable file without writing to the output folder; `execute_workflow`
runs every file and writes a "Workflow report" workbook (Files and Steps sheets).
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from app.config import temp_dir
from core import batch_engine as be
from core import excel_reader as rd
from core import table_ops as t
from core.excel_writer import TEXT_DELIMITERS, WriteError, write_table, write_workbook
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult, OperationCancelled

log = logging.getLogger(__name__)

MAX_STEPS = 20
FORMATS = ("", "xlsx", "csv", "tsv", "txt")
POLICIES = ("rename", "overwrite", "error")
PREVIEW_ROWS = 200

# Operations in addition to those of File Batch Processing. They have their own option and plan types, so they are
# run through the small adapters below.
EXTRA_OPERATIONS = {"filter_extract": "Filter and Extract", "remove_duplicates": "Remove Duplicates",
                    "find_replace": "Find and Replace"}


def operations() -> dict[str, str]:
    """id -> label of every operation that can be a workflow step."""
    ops = {k: v.label for k, v in be.OPERATIONS.items()}
    ops.update(EXTRA_OPERATIONS)
    return ops


def label_of(op: str) -> str:
    return operations().get(op, op)


class WorkflowConfigError(ValueError):
    """The workflow or its run settings cannot be used. The message is written for end users."""


class WorkflowError(Exception):
    """The run failed. The message is written for end users."""


@dataclass
class WorkflowStep:
    operation: str
    settings: dict
    template: str = ""          # name of the saved settings this step was made from (for display)

    @property
    def label(self) -> str:
        return label_of(self.operation)


@dataclass
class Workflow:
    name: str
    steps: list[WorkflowStep] = field(default_factory=list)
    description: str = ""

    def to_config(self) -> dict:
        return {"steps": [asdict(s) for s in self.steps]}

    @classmethod
    def from_config(cls, name: str, config: dict, description: str = "") -> "Workflow":
        try:
            steps = [WorkflowStep(str(s["operation"]), dict(s["settings"]), str(s.get("template", "")))
                     for s in config.get("steps", [])]
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise WorkflowConfigError("The saved workflow is damaged. Build it again in the Workflow Builder.") from exc
        return cls(name, steps, description)


@dataclass
class RunOptions:
    output_dir: str = ""
    overwrite: str = "rename"
    sheet: str = ""                 # blank = the first worksheet of every file
    output_format: str = ""         # blank = xlsx
    on_error: str = "continue"      # continue | stop
    write_report: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "RunOptions":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def validate_workflow(wf: Workflow) -> None:
    if not wf.name.strip():
        raise WorkflowConfigError("Give the workflow a name.")
    if len(wf.name.strip()) > 120:
        raise WorkflowConfigError("The workflow name is longer than 120 characters.")
    if not wf.steps:
        raise WorkflowConfigError("Add at least one step.")
    if len(wf.steps) > MAX_STEPS:
        raise WorkflowConfigError(f"A workflow can have at most {MAX_STEPS} steps.")
    ops = operations()
    for n, step in enumerate(wf.steps, 1):
        if step.operation not in ops:
            raise WorkflowConfigError(f"Step {n}: unknown operation '{step.operation}'.")
        if not isinstance(step.settings, dict) or not step.settings:
            raise WorkflowConfigError(f"Step {n} ({step.label}) has no settings.")
        try:
            _options_for(step, 0)
        except WorkflowConfigError as exc:
            raise WorkflowConfigError(f"Step {n} ({step.label}): {exc}") from exc


    headers = {bool(s.settings.get("has_header", True)) for s in wf.steps}
    if len(headers) > 1:
        raise WorkflowConfigError("The steps disagree about 'first row contains headers'. Use the same setting in every "
                                  "step: each step passes its result, with its header row, to the next one.")


def validate_run(o: RunOptions) -> None:
    if o.output_format not in FORMATS:
        raise WorkflowConfigError("Output format: leave blank or use xlsx, csv, tsv or txt.")
    if o.overwrite not in POLICIES:
        raise WorkflowConfigError("The overwrite option must be rename, overwrite or error.")
    if o.on_error not in ("continue", "stop"):
        raise WorkflowConfigError("On a problem: continue or stop.")
    if not (o.output_dir or "").strip():
        raise WorkflowConfigError("Choose an output folder.")


# --------------------------------------------------------------------------- one step
@dataclass
class StepLog:
    number: int
    label: str
    status: str                  # Done | No change | Stopped | Failed
    rows_in: int = 0
    rows_out: int = 0
    message: str = ""


def _options_for(step: WorkflowStep, number: int, sheet: str = "", out_dir: str = "", name: str = ""):
    """Engine options of a step with the workflow's own sheet / output choices applied."""
    op = step.operation
    settings = dict(step.settings)
    try:
        if op in be.OPERATIONS:
            o = be.BatchOptions(op, settings, step.template, sheet=sheet, output_format="xlsx",
                                output_dir=out_dir or "x", overwrite="overwrite")
            opts = be.file_options(o)
            opts.output_name = name
            return opts
        if op == "filter_extract":
            from core.filter_engine import FilterOptions
            opts = FilterOptions.from_dict(settings)
            opts.outputs, opts.layout = "matching", "files"
            opts.sheet = sheet or None
        elif op == "remove_duplicates":
            from core.duplicates_engine import DuplicatesOptions
            opts = DuplicatesOptions.from_dict(settings)
            opts.write_duplicates, opts.layout = False, "files"
            opts.sheet = sheet or None
        else:
            from core.replace_engine import ReplaceOptions
            opts = ReplaceOptions.from_dict(settings)
            opts.sheets = [sheet] if sheet else None
        opts.output_format, opts.output_dir, opts.output_name = "xlsx", out_dir or "x", name
        opts.overwrite = "overwrite"
        return opts
    except be.BatchConfigError as exc:
        raise WorkflowConfigError(str(exc)) from exc
    except (TypeError, KeyError, ValueError, AttributeError) as exc:
        raise WorkflowConfigError(f"the saved settings could not be read ({exc}).") from exc


def _count_rows(path: Path, header: bool = True) -> int:
    try:
        infos = rd.list_sheets(path)
        rows = infos[0].rows if infos and infos[0].rows is not None else 0
        return max(0, rows - (1 if header else 0))
    except rd.FileReadError:
        return 0


def _run_step(ctx: JobContext, step: WorkflowStep, number: int, source: Path, workdir: Path, sheet: str
              ) -> tuple[StepLog, Path]:
    """Run one step. Returns its log and the file the next step should read (the source itself if nothing changed)."""
    name = f"step{number}"
    opts = _options_for(step, number, sheet, str(workdir), name)
    op = step.operation
    log_ = StepLog(number, step.label, "Done")
    if op in be.OPERATIONS:
        plan = be._plan_fn(be.OPERATIONS[op])(source, opts, ctx)
        log_.rows_in = plan.rows_in
        if plan.blocked:
            log_.status, log_.message = "Stopped", plan.blocked
            return log_, source
        if not plan.changed:
            log_.status, log_.message, log_.rows_out = "No change", "Nothing to change.", plan.rows_in
            plan.release()
            return log_, source
        res = t.execute_plan(ctx, plan)
        log_.rows_out, log_.message = res.data.rows, plan.summary
        plan.release()
        return log_, Path(res.data.path)
    if op == "filter_extract":
        from core import filter_engine as eng
        plan = eng.plan_filter(source, opts, ctx)
        log_.rows_in = plan.total_rows
        if not plan.can_run:
            log_.status, log_.message = "Stopped", "No rows match the filter, so there is nothing to continue with."
            plan.release()
            return log_, source
        res = eng.execute_filter(ctx, plan)
        log_.rows_out, log_.message = plan.matching, plan.summary()
    elif op == "remove_duplicates":
        from core import duplicates_engine as eng
        plan = eng.plan_duplicates(source, opts, ctx)
        log_.rows_in = plan.total_rows
        if not plan.can_run:
            log_.status, log_.message, log_.rows_out = "No change", "No duplicates found.", plan.total_rows
            plan.release()
            return log_, source
        res = eng.execute_duplicates(ctx, plan)
        log_.rows_out = plan.total_rows if opts.mode == "mark" else plan.kept_rows
        log_.message = plan.summary()
    else:
        from core import replace_engine as eng
        plan = eng.plan_replace(source, opts, ctx)
        log_.rows_in = _count_rows(source, opts.has_header)
        if not plan.can_run:
            log_.status, log_.message, log_.rows_out = "No change", "Nothing to replace.", log_.rows_in
            plan.release()
            return log_, source
        res = eng.execute_replace(ctx, plan)
        log_.rows_out, log_.message = log_.rows_in, plan.summary()
    plan.release()
    return log_, Path(res.output_files[0])


@dataclass
class ChainResult:
    status: str                  # Done | Unchanged | Stopped | Failed
    steps: list[StepLog]
    final: Path | None = None    # the last file in the temporary folder (None when nothing changed)
    message: str = ""


_USER_ERRORS = (t.TableOpConfigError, t.TableOpError, rd.FileReadError, WriteError, FileExistsError, OSError,
                ValueError)


def _error_text(exc: Exception) -> str:
    if isinstance(exc, _USER_ERRORS):
        return str(exc) or exc.__class__.__name__
    return f"Unexpected problem ({exc.__class__.__name__})."


def run_chain(ctx: JobContext, wf: Workflow, source: Path, workdir: Path, sheet: str = "") -> ChainResult:
    """Run every step on `source`. Intermediate files are written inside `workdir`."""
    current, logs = source, []
    n = len(wf.steps)
    for number, step in enumerate(wf.steps, 1):
        ctx.check_cancelled()
        child = ctx.child(lambda pct, msg, k=number: ctx.progress(0, f"Step {k} of {n}: {msg}" if msg else ""))
        try:
            entry, produced = _run_step(child, step, number, current, workdir, sheet if number == 1 else "")
        except OperationCancelled:
            raise
        except Exception as exc:                          # noqa: BLE001 - one bad file never crashes the run
            if not isinstance(exc, _USER_ERRORS):
                log.exception("Workflow step failed: %s", step.operation)
            logs.append(StepLog(number, step.label, "Failed", message=_error_text(exc)))
            return ChainResult("Failed", logs, None, f"Step {number} ({step.label}): {_error_text(exc)}")
        logs.append(entry)
        if entry.status == "Stopped":
            return ChainResult("Stopped", logs, None, f"Step {number} ({step.label}): {entry.message}")
        current = produced
    if current == source:
        return ChainResult("Unchanged", logs, None, "No step changed anything, so no file was written.")
    return ChainResult("Done", logs, current)


def _publish(cur: Path, original: Path, out_dir: Path, stem: str, fmt: str, policy: str, ctx: JobContext) -> Path:
    """Copy / convert the final intermediate file into the output folder (never over the original)."""
    fmt = fmt or "xlsx"
    target = out_dir / f"{stem}.{fmt}"
    if policy == "error" and target.exists():
        raise FileExistsError(f"{target.name} already exists and the option is 'stop'.")
    final = resolve_output_path(target, "overwrite" if policy == "overwrite" else "rename", [original])
    out_dir.mkdir(parents=True, exist_ok=True)
    if fmt == "xlsx":
        fd, tmp = tempfile.mkstemp(dir=str(out_dir), prefix=".wf_", suffix=".tmp")
        os.close(fd)
        try:
            shutil.copyfile(cur, tmp)
            os.replace(tmp, final)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return final
    res = write_table(rd.iter_chunks(cur, None, ctx=ctx), final, fmt=fmt, policy="overwrite", protected=[original],
                      delimiter=TEXT_DELIMITERS[fmt], ctx=ctx)
    return Path(res.path)


# --------------------------------------------------------------------------- plan
@dataclass
class FilePlan:
    source: Path
    status: str = "Ready"        # Ready | Problem
    message: str = ""
    sheet: str = ""


@dataclass
class WorkflowPlan:
    workflow: Workflow
    options: RunOptions
    items: list[FilePlan]
    summary: str
    test_file: str = ""
    test: ChainResult | None = None
    preview: pl.DataFrame | None = None
    warnings: list[str] = field(default_factory=list)
    fingerprints: dict[str, tuple[int, float]] = field(default_factory=dict)

    @property
    def ready(self) -> list[FilePlan]:
        return [i for i in self.items if i.status == "Ready"]

    @property
    def can_run(self) -> bool:
        return bool(self.ready)

    @property
    def sources(self) -> list[Path]:
        return [i.source for i in self.ready]

    def release(self) -> None:
        pass


def _fingerprint(paths: list[Path]) -> dict[str, tuple[int, float]]:
    out = {}
    for p in paths:
        st = p.stat()
        out[str(p)] = (st.st_size, st.st_mtime)
    return out


def _stem(wf: Workflow, source: Path) -> str:
    slug = sanitize_filename(wf.name.strip(), "workflow")[:40]
    return f"{source.stem}_{slug}"


def plan_workflow(files: list[str | Path], wf: Workflow, options: RunOptions, ctx: JobContext | None = None
                  ) -> WorkflowPlan:
    ctx = ctx or JobContext()
    validate_workflow(wf)
    validate_run(options)
    if not files:
        raise WorkflowConfigError("Choose at least one file.")
    out_dir = Path(options.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise WorkflowConfigError(f"The output location is a file, not a folder: {out_dir}")
    items, seen = [], set()
    for raw in files:
        p = Path(raw)
        if str(p).lower() in seen:
            continue
        seen.add(str(p).lower())
        item = FilePlan(p)
        items.append(item)
        try:
            src = t.check_source(p)
            names = [s.name for s in rd.list_sheets(src)]
            item.sheet = t.pick_sheet(names, options.sheet.strip() or None)
        except (t.TableOpConfigError, rd.FileReadError) as exc:
            item.status, item.message = "Problem", str(exc)
    ready = [i for i in items if i.status == "Ready"]
    if not ready:
        why = next((f"{i.source.name}: {i.message}" for i in items if i.message), "")
        raise WorkflowConfigError("None of the chosen files can be used. " + why)
    work = Path(tempfile.mkdtemp(prefix="workflow_", dir=str(temp_dir())))
    test, test_file, preview = None, "", None
    try:
        for item in ready[:3]:
            ctx.check_cancelled()
            ctx.progress(30, f"Testing the workflow on {item.source.name}…")
            sub = work / "t"
            shutil.rmtree(sub, ignore_errors=True)
            sub.mkdir(parents=True)
            test = run_chain(ctx, wf, item.source, sub, options.sheet.strip())
            test_file = item.source.name
            if test.final is not None:
                try:
                    preview = rd.read_table(test.final, max_rows=PREVIEW_ROWS)
                except rd.FileReadError:
                    preview = None
            if test.status in ("Done", "Unchanged"):
                break
            item.status, item.message = "Problem", test.message          # this file cannot run the workflow
    finally:
        shutil.rmtree(work, ignore_errors=True)
    ready = [i for i in items if i.status == "Ready"]
    if not ready:
        raise WorkflowConfigError("The workflow does not work with the chosen files. " + (test.message if test else ""))
    warnings = [f"The test ran on {test_file}. The other files are checked when they run; a file that does not fit is "
                "stopped and listed in the report."]
    if test is not None:
        warnings.extend(f"Test, step {x.number} ({x.label}): {x.status}"
                        + (f", {x.rows_in:,} → {x.rows_out:,} rows" if x.status in ('Done', 'No change') else "")
                        + (f" – {x.message}" if x.message and x.status != "Done" else "") for x in test.steps)
    if test is not None and test.status == "Unchanged":
        warnings.append(f"On {test_file} no step would change anything. Files that do not change get no output.")
    bad = len(items) - len(ready)
    summary = (f"Workflow '{wf.name}' ({len(wf.steps)} step(s)): {len(ready)} of {len(items)} file(s) will be processed"
               + (f" • {bad} with a problem" if bad else ""))
    plan = WorkflowPlan(wf, options, items, summary, test_file, test, preview, warnings,
                        _fingerprint([i.source for i in ready]))
    ctx.progress(100, "Plan ready")
    return plan


def plan_job(ctx: JobContext, files: list[str | Path], wf: Workflow, options: RunOptions) -> JobResult:
    plan = plan_workflow(files, wf, options, ctx)
    return JobResult(records=len(plan.ready), summary=plan.summary, data=plan)


# --------------------------------------------------------------------------- execute
@dataclass
class FileRun:
    source: str
    status: str                  # Done | Unchanged | Stopped | Failed
    output: str = ""
    rows_out: int = 0
    message: str = ""
    steps: list[StepLog] = field(default_factory=list)


@dataclass
class WorkflowResult:
    files: list[FileRun]
    warnings: list[str]
    report: str = ""

    def count(self, status: str) -> int:
        return sum(1 for f in self.files if f.status == status)

    @property
    def done(self) -> int:
        return self.count("Done")


def _report(runs: list[FileRun], wf: Workflow, stamp: str) -> dict[str, pl.DataFrame]:
    files = pl.DataFrame({
        "File": [Path(r.source).name for r in runs], "Folder": [str(Path(r.source).parent) for r in runs],
        "Result": [r.status for r in runs], "Rows out": [r.rows_out for r in runs],
        "New file": [Path(r.output).name if r.output else "" for r in runs], "Message": [r.message for r in runs]},
        schema={"File": pl.Utf8, "Folder": pl.Utf8, "Result": pl.Utf8, "Rows out": pl.Int64, "New file": pl.Utf8,
                "Message": pl.Utf8})
    rows = [(Path(r.source).name, s.number, s.label, s.status, s.rows_in, s.rows_out, s.message)
            for r in runs for s in r.steps]
    steps = pl.DataFrame({"File": [x[0] for x in rows], "Step": [x[1] for x in rows], "Operation": [x[2] for x in rows],
                          "Result": [x[3] for x in rows], "Rows in": [x[4] for x in rows],
                          "Rows out": [x[5] for x in rows], "Message": [x[6] for x in rows]},
                         schema={"File": pl.Utf8, "Step": pl.Int64, "Operation": pl.Utf8, "Result": pl.Utf8,
                                 "Rows in": pl.Int64, "Rows out": pl.Int64, "Message": pl.Utf8})
    info = pl.DataFrame({"Item": ["Workflow", "Steps", "Created"] + [f"Step {i}" for i in range(1, len(wf.steps) + 1)],
                         "Value": [wf.name, str(len(wf.steps)), stamp] + [s.label for s in wf.steps]})
    return {"Files": files, "Steps": steps, "Workflow": info}


def execute_workflow(ctx: JobContext, plan: WorkflowPlan) -> JobResult:
    wf, o = plan.workflow, plan.options
    ready = plan.ready
    if not ready:
        raise WorkflowError("There is no file to process.")
    for p, (size, mtime) in plan.fingerprints.items():
        try:
            st = Path(p).stat()
        except OSError as exc:
            raise WorkflowError(f"{Path(p).name} is no longer available. Create the plan again.") from exc
        if (st.st_size, st.st_mtime) != (size, mtime):
            raise WorkflowError(f"{Path(p).name} changed after the plan was made. Create the plan again.")
    out_dir = Path(o.output_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="workflow_", dir=str(temp_dir())))
    runs: list[FileRun] = []
    outputs: list[str] = []
    warnings: list[str] = []
    stopped = False
    try:
        for n, item in enumerate(ready):
            ctx.check_cancelled()
            base, span = 5 + 88 * n / len(ready), 88 / len(ready)
            ctx.progress(base, f"{item.source.name} ({n + 1} of {len(ready)})…")
            sub = work / f"f{n}"
            sub.mkdir()
            child = ctx.child(lambda pct, msg, b=base, nm=item.source.name: ctx.progress(b, f"{nm}: {msg}" if msg else nm))
            run = FileRun(str(item.source), "Failed")
            try:
                chain = run_chain(child, wf, item.source, sub, o.sheet.strip())
                run.status, run.steps, run.message = chain.status, chain.steps, chain.message
                if chain.status == "Done":
                    assert chain.final is not None
                    final = _publish(chain.final, item.source, out_dir, _stem(wf, item.source), o.output_format,
                                     o.overwrite, child)
                    run.output = str(final)
                    run.rows_out = chain.steps[-1].rows_out
                    outputs.append(run.output)
            except OperationCancelled:
                raise
            except Exception as exc:                      # noqa: BLE001
                run.status, run.message = "Failed", _error_text(exc)
                if not isinstance(exc, _USER_ERRORS):
                    log.exception("Workflow run failed")
            finally:
                shutil.rmtree(sub, ignore_errors=True)
            runs.append(run)
            if run.status in ("Failed", "Stopped") and o.on_error == "stop":
                stopped = True
                break
        for item in plan.items:
            if item.status == "Problem":
                runs.append(FileRun(str(item.source), "Failed", message=item.message))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if stopped:
        warnings.append("Stopped at the first problem: the remaining files were not processed.")
        done = {r.source for r in runs}
        runs.extend(FileRun(str(i.source), "Stopped", message="Not processed (stopped earlier).")
                    for i in ready if str(i.source) not in done)
    data = WorkflowResult(runs, warnings)
    if o.write_report:
        try:
            stamp = dt.datetime.now().strftime("%Y-%m-%d %H%M%S")
            rep = write_workbook(_report(runs, wf, stamp), out_dir / f"Workflow report {stamp}.xlsx", policy="rename",
                                 protected=[i.source for i in ready])
            data.report = str(rep.path)
        except (WriteError, OSError) as exc:
            warnings.append(f"The workflow report could not be written: {exc}")
    if not data.done and not data.count("Unchanged"):
        first = next((f.message for f in runs if f.message), "")
        raise WorkflowError(f"No file was processed. {first}".strip())
    ctx.progress(100, "Done")
    extra = ", ".join(f"{data.count(s)} {s.lower()}" for s in ("Unchanged", "Stopped", "Failed") if data.count(s))
    summary = f"Workflow '{wf.name}': {data.done} of {len(runs)} file(s) processed" + (f" • {extra}" if extra else "")
    return JobResult(records=sum(r.rows_out for r in runs), output_files=outputs + ([data.report] if data.report else []),
                     summary=summary, data=data)


execute_job = execute_workflow


def run_workflow(ctx: JobContext, files: list[str | Path], wf: Workflow, options: RunOptions) -> JobResult:
    return execute_workflow(ctx, plan_workflow(files, wf, options, ctx))
