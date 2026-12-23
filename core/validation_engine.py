"""Data Validation (no Qt imports): check the cells of one worksheet against rules and report every problem.
Output is a NEW workbook (see core/table_ops.py); the source is never changed.

Each rule (`ValRule`) = column + check (+ values). Empty cells pass every check except `required` and `unique`.
  required     the cell must not be empty
  unique       no two rows may have the same (case-insensitive, trimmed) non-empty value; all rows involved are flagged
  type         `value`: number | whole_number | date | email
  range        number between `value` (min) and `value2` (max); either may be left empty
  length       text length between `value` (min) and `value2` (max) characters
  list         value must be one of the allowed values in `value` (separated by ; , or new lines; case-insensitive)
  pattern      text must match the regular expression `value` (Rust syntax, anywhere in the text; use ^ $ for all of it)
  date_range   date between `value` (earliest) and `value2` (latest), e.g. 2024-01-01
  compare      this column `value` (= <> > >= < <=) `column2` on the same row (numbers or dates)
`message` replaces the default text. Numbers may be text ("1,250", "$7", "(40)"); dates use `day_first` for 03/04/2024.

Result: the data plus a validation column ("OK" or the problems joined by "; ") — `output` "flag" (all rows),
"valid" (only rows without problems) or "invalid" (only rows with problems). XLSX output also gets the worksheets
"Issues" (one line per problem: row, column, value, rule, message) and "Rule summary".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult
from core.textops_engine import as_text
from core.typeconv_engine import TypeConvOptions, _blank_text, _to_datetime, _to_float

TableOpConfigError = t.TableOpConfigError
CHECKS = ("required", "unique", "type", "range", "length", "list", "pattern", "date_range", "compare")
TYPES = ("number", "whole_number", "date", "email")
COMPARE_OPS = ("=", "<>", ">", ">=", "<", "<=")
OUTPUTS = ("flag", "valid", "invalid")
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
MAX_ISSUES_SHOWN = 5000
MAX_ISSUES_WRITTEN = 100_000
_NUM = TypeConvOptions()


class ValidationConfigError(t.TableOpConfigError):
    pass


@dataclass
class ValRule:
    column: str
    check: str
    value: str = ""
    value2: str = ""
    column2: str = ""
    message: str = ""


@dataclass
class ValidationOptions(t.CommonOptions):
    rules: list[ValRule] = field(default_factory=list)
    output: str = "flag"
    validation_column: str = "Validation"
    day_first: bool = True

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["rules"] = [r if isinstance(r, ValRule) else ValRule(**r) for r in d.get("rules", [])]
        return d


def _number(text: str, what: str, n: int) -> float | None:
    if not text.strip():
        return None
    try:
        return float(text.replace(",", "").strip())
    except ValueError as exc:
        raise ValidationConfigError(f"Rule {n}: {what} '{text}' is not a number.") from exc


def _date(text: str, what: str, n: int, day_first: bool):
    if not text.strip():
        return None
    s, _ = _to_datetime(pl.Series([text.strip()]), TypeConvOptions(day_first=day_first))
    if s[0] is None:
        raise ValidationConfigError(f"Rule {n}: {what} '{text}' is not a date (use e.g. 2024-03-31).")
    return s[0]


def allowed_values(text: str) -> list[str]:
    return [v.strip() for v in re.split(r"[;\n,]", text) if v.strip()]


def validate_rule(r: ValRule, n: int, day_first: bool = True) -> None:
    p = f"Rule {n}: "
    if r.check not in CHECKS:
        raise ValidationConfigError(p + f"unknown check '{r.check}'.")
    if not r.column.strip():
        raise ValidationConfigError(p + "choose a column.")
    if r.check == "type" and r.value not in TYPES:
        raise ValidationConfigError(p + f"type must be one of: {', '.join(TYPES)}.")
    if r.check in ("range", "length"):
        lo, hi = _number(r.value, "the minimum", n), _number(r.value2, "the maximum", n)
        if lo is None and hi is None:
            raise ValidationConfigError(p + "enter a minimum, a maximum or both.")
        if lo is not None and hi is not None and lo > hi:
            raise ValidationConfigError(p + "the minimum is larger than the maximum.")
    if r.check == "list" and not allowed_values(r.value):
        raise ValidationConfigError(p + "enter the allowed values.")
    if r.check == "pattern":
        if not r.value:
            raise ValidationConfigError(p + "enter the pattern.")
        try:
            pl.Series(["a"]).str.contains(r.value)
        except Exception as exc:
            raise ValidationConfigError(p + f"'{r.value}' is not a valid pattern.") from exc
    if r.check == "date_range":
        lo, hi = _date(r.value, "the earliest date", n, day_first), _date(r.value2, "the latest date", n, day_first)
        if lo is None and hi is None:
            raise ValidationConfigError(p + "enter an earliest date, a latest date or both.")
        if lo is not None and hi is not None and lo > hi:
            raise ValidationConfigError(p + "the earliest date is after the latest date.")
    if r.check == "compare":
        if r.value not in COMPARE_OPS:
            raise ValidationConfigError(p + f"the comparison must be one of: {' '.join(COMPARE_OPS)}.")
        if not r.column2.strip():
            raise ValidationConfigError(p + "choose the column to compare with.")


def validate_options(o: ValidationOptions) -> None:
    if not o.rules:
        raise ValidationConfigError("Add at least one rule.")
    for i, r in enumerate(o.rules, 1):
        validate_rule(r, i, o.day_first)
    if o.output not in OUTPUTS:
        raise ValidationConfigError("Output must be flag, valid or invalid.")
    if not o.validation_column.strip():
        raise ValidationConfigError("Enter a name for the validation column.")


def _bounds_text(lo, hi, unit: str = "") -> str:
    fmt = lambda x: (f"{x:g}" if isinstance(x, float) else str(x))
    if lo is not None and hi is not None:
        return f"between {fmt(lo)} and {fmt(hi)}{unit}"
    return f"at least {fmt(lo)}{unit}" if lo is not None else f"at most {fmt(hi)}{unit}"


def evaluate_rule(frame: pl.DataFrame, r: ValRule, o: ValidationOptions) -> tuple[pl.Series, str, str]:
    """(failed mask, default message, resolved column name)."""
    col = t.find_column(frame, r.column)
    s = frame[col]
    text = as_text(s)
    blank = _blank_text(text).is_null()
    nonblank = ~blank
    conv = TypeConvOptions(day_first=o.day_first)
    if r.check == "required":
        return blank, "is required", col
    if r.check == "unique":
        key = pl.select(pl.when(blank).then(None).otherwise(text.str.strip_chars().str.to_lowercase())).to_series()
        dup = key.is_duplicated() & key.is_not_null()
        return dup, "is not unique", col
    if r.check == "type":
        if r.value == "email":
            return nonblank & ~text.str.contains(EMAIL).fill_null(False), "is not a valid e-mail address", col
        if r.value == "date":
            d, _ = _to_datetime(s, conv)
            return nonblank & d.is_null(), "is not a valid date", col
        n = _to_float(s, _NUM) if s.dtype == pl.String else s.cast(pl.Float64, strict=False)
        bad = nonblank & n.is_null()
        if r.value == "whole_number":
            bad = bad | (n.is_not_null() & (n != n.floor()).fill_null(False))
            return bad, "is not a whole number", col
        return bad, "is not a number", col
    if r.check == "range":
        lo, hi = _number(r.value, "", 0), _number(r.value2, "", 0)
        n = _to_float(s, _NUM) if s.dtype == pl.String else s.cast(pl.Float64, strict=False)
        bad = nonblank & n.is_null()
        if lo is not None:
            bad = bad | (n < lo).fill_null(False)
        if hi is not None:
            bad = bad | (n > hi).fill_null(False)
        return bad, f"must be a number {_bounds_text(lo, hi)}", col
    if r.check == "length":
        lo, hi = _number(r.value, "", 0), _number(r.value2, "", 0)
        ln = text.str.strip_chars().str.len_chars()
        bad = pl.Series([False] * len(ln))
        if lo is not None:
            bad = bad | (ln < lo).fill_null(False)
        if hi is not None:
            bad = bad | (ln > hi).fill_null(False)
        return nonblank & bad, f"must be {_bounds_text(lo, hi, ' characters')}", col
    if r.check == "list":
        allowed = [v.lower() for v in allowed_values(r.value)]
        norm = text.str.strip_chars().str.to_lowercase()
        return nonblank & ~norm.is_in(allowed), f"must be one of: {', '.join(allowed_values(r.value))}", col
    if r.check == "pattern":
        return nonblank & ~text.str.contains(r.value).fill_null(False), f"does not match the pattern {r.value}", col
    if r.check == "date_range":
        lo, hi = _date(r.value, "", 0, o.day_first), _date(r.value2, "", 0, o.day_first)
        d, _ = _to_datetime(s, conv)
        bad = nonblank & d.is_null()
        if lo is not None:
            bad = bad | (d < lo).fill_null(False)
        if hi is not None:
            bad = bad | (d > hi).fill_null(False)
        fmt = lambda x: x.date().isoformat() if x is not None else None
        return bad, f"must be a date {_bounds_text(fmt(lo), fmt(hi))}", col
    col2 = t.find_column(frame, r.column2)
    s2 = frame[col2]
    n1 = _to_float(s, _NUM) if s.dtype == pl.String else s.cast(pl.Float64, strict=False)
    n2 = _to_float(s2, _NUM) if s2.dtype == pl.String else s2.cast(pl.Float64, strict=False)
    present = nonblank & ~_blank_text(as_text(s2)).is_null()
    both_numbers = bool((n1.is_not_null() | ~nonblank).all() and (n2.is_not_null() | ~present | _blank_text(as_text(s2)).is_null()).all())
    if both_numbers:
        a, b = n1, n2
    else:
        a, b = _to_datetime(s, conv)[0], _to_datetime(s2, conv)[0]
    ok = {"=": a.eq_missing(b), "<>": a.ne_missing(b), ">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[r.value]
    return present & ~ok.fill_null(False), f"must be {r.value} {col2}", col


def validate_frame(frame: pl.DataFrame, o: ValidationOptions, row_offset: int):
    """(result, stats, issues frame, rule summary, notes)."""
    n = frame.height
    messages: list[list[str]] = [[] for _ in range(n)]
    issues: list[dict] = []
    stats: list[dict] = []
    for i, r in enumerate(o.rules, 1):
        mask, default, col = evaluate_rule(frame, r, o)
        rows = [k for k, f in enumerate(mask.to_list()) if f]
        msg = r.message.strip() or f"{col} {default}"
        vals = frame[col]
        for k in rows:
            messages[k].append(msg)
            issues.append({"Row": k + row_offset, "Column": col, "Value": None if vals[k] is None else str(vals[k]),
                           "Rule": f"{i}. {r.check}", "Message": msg})
        stats.append({"rule": f"{i}. {r.check}", "column": col, "problem": msg, "failed": f"{len(rows):,}",
                      "example": next((str(vals[k]) for k in rows if vals[k] is not None), "")})
    bad_rows = [bool(m) for m in messages]
    check = pl.Series(o.validation_column.strip(), ["; ".join(m) if m else "OK" for m in messages], dtype=pl.String)
    result = frame.with_columns(check) if o.validation_column.strip().lower() not in {c.lower() for c in frame.columns} \
        else frame.drop(next(c for c in frame.columns if c.lower() == o.validation_column.strip().lower())).with_columns(check)
    notes = []
    if o.validation_column.strip().lower() in {c.lower() for c in frame.columns}:
        notes.append(f"The existing column '{o.validation_column.strip()}' was replaced.")
    invalid = pl.Series(bad_rows, dtype=pl.Boolean)
    if o.output == "valid":
        result = result.filter(~invalid).drop(o.validation_column.strip())
    elif o.output == "invalid":
        result = result.filter(invalid)
    issue_df = pl.DataFrame(issues, schema={"Row": pl.Int64, "Column": pl.String, "Value": pl.String, "Rule": pl.String,
                                            "Message": pl.String}) if issues else \
        pl.DataFrame(schema={"Row": pl.Int64, "Column": pl.String, "Value": pl.String, "Rule": pl.String, "Message": pl.String})
    summary = pl.DataFrame({"Rule": [s["rule"] for s in stats], "Column": [s["column"] for s in stats],
                            "Problem": [s["problem"] for s in stats], "Rows failed": [int(s["failed"].replace(",", "")) for s in stats]})
    return result, stats, issue_df, summary, notes, int(invalid.sum())


def _build_factory(src: Path, o: ValidationOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        ctx.progress(55, "Checking the rules…")
        offset = 2 if o.has_header else 1
        result, stats, issues, summary_df, notes, bad = validate_frame(st.frame, o, offset)
        ctx.check_cancelled()
        extra = {}
        if issues.height:
            if issues.height > MAX_ISSUES_WRITTEN:
                notes.append(f"Only the first {MAX_ISSUES_WRITTEN:,} of {issues.height:,} problems are written to the "
                             "Issues sheet.")
            extra["Issues"] = issues.head(MAX_ISSUES_WRITTEN)
        extra["Rule summary"] = summary_df
        blocked = "No row has a problem, so there is nothing to list." if o.output == "invalid" and bad == 0 else ""
        if not blocked and result.height == 0:
            blocked = "No row is valid."
        ok = st.frame.height - bad
        text = (f"{st.frame.height:,} row(s) checked • {ok:,} valid • {bad:,} with problems • "
                f"{issues.height:,} problem(s)")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, True, stats,
                       warnings + notes, text, issues.head(MAX_ISSUES_SHOWN) if issues.height else None, blocked, extra)
    return build


def plan_validation(source: str | Path, options: ValidationOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = ValidationOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    return t.make_plan("validation", "validated", [src], o, _build_factory(src, o), ctx, "Nothing to write.")


def plan_job(ctx: JobContext, source: str | Path, options: ValidationOptions) -> JobResult:
    return t.plan_result(plan_validation(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_validation(ctx: JobContext, source: str | Path, options: ValidationOptions) -> JobResult:
    plan = plan_validation(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
