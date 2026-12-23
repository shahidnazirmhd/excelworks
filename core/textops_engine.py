"""Text Transformation (no Qt imports): an ordered list of steps that clean, reshape and extract text in the columns of
one worksheet. Output is a NEW file (see core/table_ops.py); the source is never changed.

Steps (`TextStep.op`) and their modes:

  trim      mode edges (remove spaces at both ends) | all (also collapse runs of spaces/tabs/line breaks to one space)
  case      mode upper | lower | title | sentence
  replace   `text` -> `text2`; `regex` for patterns (Rust syntax, $1 for groups); `case_sensitive`
  remove    mode digits | letters | punctuation | spaces | control | chars (the characters in `text`)
  pad       mode left | right; `text` = one pad character; `number` = width (longer values are left alone)
  extract   mode first | last (`number` characters) | before | after (`text` = delimiter, `from_end` = use the last
            occurrence) | between (`text` ... `text2`) | regex (`text`; group 1 if the pattern has one) |
            digits | letters | email.  `if_missing`: "blank" (default) or "keep" the whole value when nothing is found
  split     `text` = delimiter; `number` parts (0 = as many as needed, at most 100; the last part keeps the rest when
            a number is given); `names` for the new columns (default "<column> 1", "<column> 2" …);
            `keep_original`; parts are trimmed
  merge     `columns` (two or more) joined with `text`; `skip_empty` leaves out empty parts; `target` is required;
            `keep_original` False removes the merged columns

Every step reads `column` (merge: `columns`) and writes to `target`. An empty target means "in place". A target that
already exists replaces that column (reported); a new target is inserted right after the source column. Steps run in
order, so a step sees the columns and values created by the earlier ones.

Empty cells stay empty. Numbers and dates are read as their text (a whole number 7 is "7"); a numeric column becomes
text only if a value really changes. If nothing changes and no column is added, Export is disabled.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult
from core.typeconv_engine import TypeConvOptions, _to_text

TableOpConfigError = t.TableOpConfigError
OPS = ("trim", "case", "replace", "remove", "pad", "extract", "split", "merge")
MODES = {
    "trim": ("edges", "all"),
    "case": ("upper", "lower", "title", "sentence"),
    "remove": ("digits", "letters", "punctuation", "spaces", "control", "chars"),
    "pad": ("left", "right"),
    "extract": ("first", "last", "before", "after", "between", "regex", "digits", "letters", "email"),
}
DEFAULT_MODE = {"trim": "edges", "case": "upper", "remove": "digits", "pad": "left", "extract": "first"}
MAX_PARTS = 100
MAX_CHANGES_SHOWN = 5000
EMAIL_RE = r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}"
_PLAIN = TypeConvOptions()


class TextOpsConfigError(t.TableOpConfigError):
    pass


@dataclass
class TextStep:
    op: str
    column: str = ""
    target: str = ""
    mode: str = ""
    text: str = ""
    text2: str = ""
    number: int = 0
    columns: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    regex: bool = False
    case_sensitive: bool = False
    keep_original: bool = True
    skip_empty: bool = True
    if_missing: str = "blank"
    from_end: bool = False

    def label(self) -> str:
        m = f" ({self.mode})" if self.mode else ""
        return {"trim": "Trim", "case": "Change case", "replace": "Replace", "remove": "Remove characters",
                "pad": "Pad", "extract": "Extract", "split": "Split", "merge": "Merge"}[self.op] + m


@dataclass
class TextOpsOptions(t.CommonOptions):
    steps: list[TextStep] = field(default_factory=list)

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["steps"] = [s if isinstance(s, TextStep) else TextStep(**s) for s in d.get("steps", [])]
        return d


# --------------------------------------------------------------------------- validation
def _regex_ok(pattern: str, what: str) -> None:
    try:
        pl.Series(["a"]).str.contains(pattern)
    except Exception as exc:  # polars raises its own error types for a bad regex
        raise TextOpsConfigError(f"{what} '{pattern}' is not a valid pattern.") from exc


def validate_step(s: TextStep, n: int) -> None:
    p = f"Step {n} ({s.op}): "
    if s.op not in OPS:
        raise TextOpsConfigError(f"Step {n}: unknown operation '{s.op}'.")
    if not s.mode and s.op in DEFAULT_MODE:
        s.mode = DEFAULT_MODE[s.op]
    if s.op in MODES and s.mode not in MODES[s.op]:
        raise TextOpsConfigError(p + f"mode must be one of: {', '.join(MODES[s.op])}.")
    if s.op == "merge":
        if len([c for c in s.columns if c.strip()]) < 2:
            raise TextOpsConfigError(p + "choose at least two columns to merge.")
        if not s.target.strip():
            raise TextOpsConfigError(p + "enter a name for the merged column.")
    elif not s.column.strip():
        raise TextOpsConfigError(p + "choose a column.")
    if s.op == "replace":
        if s.text == "":
            raise TextOpsConfigError(p + "enter the text to find.")
        if s.regex:
            _regex_ok(s.text, "The pattern")
    if s.op == "remove" and s.mode == "chars" and not s.text:
        raise TextOpsConfigError(p + "enter the characters to remove.")
    if s.op == "pad":
        if len(s.text) != 1:
            raise TextOpsConfigError(p + "the pad character must be exactly one character.")
        if not 1 <= s.number <= 1000:
            raise TextOpsConfigError(p + "the width must be between 1 and 1000.")
    if s.op == "extract":
        if s.if_missing not in ("blank", "keep"):
            raise TextOpsConfigError(p + "if_missing must be blank or keep.")
        if s.mode in ("first", "last") and not 1 <= s.number <= 10000:
            raise TextOpsConfigError(p + "enter how many characters (1 or more).")
        if s.mode in ("before", "after", "between") and s.text == "":
            raise TextOpsConfigError(p + "enter the delimiter text.")
        if s.mode == "between" and s.text2 == "":
            raise TextOpsConfigError(p + "enter the closing text.")
        if s.mode == "regex":
            if not s.text:
                raise TextOpsConfigError(p + "enter the pattern.")
            _regex_ok(s.text, "The pattern")
    if s.op == "split":
        if s.text == "":
            raise TextOpsConfigError(p + "enter the delimiter.")
        if not 0 <= s.number <= MAX_PARTS:
            raise TextOpsConfigError(p + f"the number of parts must be 0 (automatic) to {MAX_PARTS}.")
        names = [x.strip() for x in s.names if x.strip()]
        if names and len({x.lower() for x in names}) != len(names):
            raise TextOpsConfigError(p + "the new column names must be different.")
        if s.number and names and len(names) != s.number:
            raise TextOpsConfigError(p + f"{len(names)} name(s) given for {s.number} part(s).")


def validate_options(o: TextOpsOptions) -> None:
    if not o.steps:
        raise TextOpsConfigError("Add at least one step.")
    for i, s in enumerate(o.steps, 1):
        validate_step(s, i)


# --------------------------------------------------------------------------- helpers
def as_text(s: pl.Series) -> pl.Series:
    if s.dtype == pl.String:
        return s
    if s.dtype == pl.Null:
        return s.cast(pl.String)
    return _to_text(s, _PLAIN)


def _class_escape(chars: str) -> str:
    return "".join("\\" + c if c in "\\^-][&~" else c for c in chars)


def _escape(text: str) -> str:
    return re.escape(text).replace("\\ ", " ") if text else text


def _title(v: str) -> str:
    return re.sub(r"(?<![\w'’])\w", lambda m: m.group(0).upper(), v.lower())


def _nonblank(s: pl.Series) -> pl.Series:
    return pl.select(pl.when(s.str.strip_chars() == "").then(None).otherwise(s)).to_series()


def _empty_to_null(s: pl.Series) -> pl.Series:
    return pl.select(pl.when(s == "").then(None).otherwise(s)).to_series()


def _extract(text: pl.Series, s: TextStep) -> pl.Series:
    m = s.mode
    if m == "first":
        return text.str.head(s.number)
    if m == "last":
        return text.str.tail(s.number)
    if m in ("before", "after"):
        d = _escape(s.text)
        pat = {("before", False): rf"(?s)^(.*?){d}", ("before", True): rf"(?s)^(.*){d}",
               ("after", False): rf"(?s)^.*?{d}(.*)$", ("after", True): rf"(?s)^.*{d}(.*)$"}[(m, s.from_end)]
        out = text.str.extract(pat, 1)
    elif m == "between":
        out = text.str.extract(rf"(?s){_escape(s.text)}(.*?){_escape(s.text2)}", 1)
    elif m == "regex":
        groups = re.compile(s.text).groups if _py_ok(s.text) else 0
        out = text.str.extract(s.text, 1 if groups else 0)
    elif m == "email":
        out = text.str.extract(EMAIL_RE, 0)
    elif m == "digits":
        out = _empty_to_null(text.str.replace_all(r"[^0-9]", ""))
    else:
        out = _empty_to_null(text.str.replace_all(r"[^\p{L}]", ""))
    if s.if_missing == "keep":
        out = pl.select(pl.when(out.is_null()).then(text).otherwise(out)).to_series()
    return out


def _py_ok(pattern: str) -> bool:
    try:
        re.compile(pattern)
        return True
    except re.error:
        return False


def _single(text: pl.Series, s: TextStep) -> pl.Series:
    if s.op == "trim":
        return text.str.replace_all(r"\s+", " ").str.strip_chars() if s.mode == "all" else text.str.strip_chars()
    if s.op == "case":
        if s.mode == "upper":
            return text.str.to_uppercase()
        if s.mode == "lower":
            return text.str.to_lowercase()
        if s.mode == "title":
            return text.map_elements(_title, return_dtype=pl.String, skip_nulls=True)
        low = text.str.to_lowercase()
        return low.str.slice(0, 1).str.to_uppercase() + low.str.slice(1)
    if s.op == "replace":
        if s.regex:
            pat = s.text if s.case_sensitive else "(?i)" + s.text
            return text.str.replace_all(pat, s.text2, literal=False)
        if s.case_sensitive:
            return text.str.replace_all(s.text, s.text2, literal=True)
        return text.str.replace_all("(?i)" + _escape(s.text), s.text2.replace("$", "$$"), literal=False)
    if s.op == "remove":
        pat = {"digits": r"[0-9]", "letters": r"\p{L}", "punctuation": r"\p{P}", "spaces": r"\s",
               "control": r"\p{C}"}.get(s.mode) or f"[{_class_escape(s.text)}]"
        return text.str.replace_all(pat, "")
    if s.op == "pad":
        return text.str.pad_start(s.number, s.text) if s.mode == "left" else text.str.pad_end(s.number, s.text)
    return _extract(text, s)


def _split_parts(text: pl.Series, s: TextStep, base: str) -> list[tuple[str, pl.Series]]:
    parts = text.str.split(s.text)
    longest = int(parts.list.len().max() or 0)
    n = s.number or min(longest, MAX_PARTS)
    if not s.number and longest > MAX_PARTS:
        raise TextOpsConfigError(f"'{base}' splits into {longest} parts; set the number of parts (at most {MAX_PARTS}).")
    names = [x.strip() for x in s.names if x.strip()]
    if names and not s.number:
        n = len(names)
    out = []
    for i in range(max(n, 1)):
        if i == n - 1:                                     # the last part keeps everything that is left
            piece = parts.list.slice(i).list.join(s.text)
            piece = pl.select(pl.when(parts.list.len() > i).then(piece)).to_series()
        else:
            piece = parts.list.get(i, null_on_oob=True)
        piece = _empty_to_null(piece.str.strip_chars())
        out.append((names[i] if i < len(names) else f"{base} {i + 1}", piece))
    return out


# --------------------------------------------------------------------------- applying steps
def _find(frame: pl.DataFrame, name: str) -> str:
    return t.find_column(frame, name)


def _match(columns: list[str], name: str) -> str | None:
    if name in columns:
        return name
    low = name.strip().lower()
    return next((c for c in columns if c.strip().lower() == low), None)


def apply_step(frame: pl.DataFrame, s: TextStep, n: int, row_offset: int):
    """(new frame, stat dict, list of changed cells, notes, changed flag)."""
    notes: list[str] = []
    if s.op == "merge":
        cols = [_find(frame, c) for c in s.columns if c.strip()]
        parts = [as_text(frame[c]) for c in cols]
        if s.skip_empty:
            parts = [_nonblank(p) for p in parts]
        else:
            parts = [p.fill_null("") for p in parts]
        merged = pl.select(pl.concat_str([p.alias(f"c{i}") for i, p in enumerate(parts)], separator=s.text,
                                         ignore_nulls=s.skip_empty)).to_series()
        merged = _empty_to_null(merged) if s.skip_empty else merged
        anchor = max(cols, key=frame.columns.index)
        outputs = [(s.target.strip(), merged)]
        source_label, drop = ", ".join(cols), (cols if not s.keep_original else [])
    else:
        src = _find(frame, s.column)
        text = as_text(frame[src])
        anchor = src
        if s.op == "split":
            outputs = _split_parts(text, s, src)
        else:
            try:
                res = _single(text, s)
            except TextOpsConfigError:
                raise
            except Exception as exc:
                raise TextOpsConfigError(f"Step {n} ({s.op}) could not be applied: {exc}") from exc
            outputs = [((s.target.strip() or src), res)]
        source_label = src
        drop = [src] if (s.op == "split" and not s.keep_original) else []

    cur = frame
    changes: list[dict] = []
    examples: list[str] = []
    count = 0
    changed = False
    new_names: list[str] = []
    order = list(cur.columns)
    for name, series in outputs:
        existing = _match(order, name)
        if existing:
            old_raw = cur[existing]
            old = as_text(old_raw)
            diff = series.ne_missing(old)
            k = int(diff.sum())
            if k == 0:
                continue                                    # nothing differs: keep the original column and type
            if old_raw.dtype != pl.String and not (s.op in ("split", "merge")):
                notes.append(f"Step {n}: '{existing}' held {old_raw.dtype.__str__().lower()} values and is now text.")
            if existing != anchor or s.op in ("split", "merge"):
                notes.append(f"Step {n}: the existing column '{existing}' was replaced.")
            idx = [i for i, f in enumerate(diff.to_list()) if f]
            for i in idx[:MAX_CHANGES_SHOWN]:
                changes.append({"Step": f"{n}. {s.label()}", "Column": existing, "Row": i + row_offset,
                                "Before": old[i], "After": series[i]})
            examples += [f"{old[i]} → {series[i]}" for i in idx[: max(0, 3 - len(examples))]]
            cur = cur.with_columns(series.alias(existing))
            count += k
            changed = True
        else:
            pos = order.index(anchor) + 1 if anchor in order else len(order)
            cur = cur.with_columns(series.alias(name))
            order.insert(pos, name)
            anchor = name
            new_names.append(name)
            filled = int(series.is_not_null().sum())
            count += filled
            changed = True
            examples += [str(v) for v in series.drop_nulls().head(max(0, 3 - len(examples))).to_list()]
    cur = cur.select(order)
    dropped = [d for d in drop if d in cur.columns and d not in {nm for nm, _ in outputs}]
    if dropped:
        cur = cur.drop(dropped)
        changed = True
    result = ", ".join(new_names) + (" (new)" if new_names else "") if new_names else \
        (outputs[0][0] if outputs else "") + " (in place)"
    if dropped:
        result += f"; removed {', '.join(dropped)}"
    stat = {"step": f"{n}. {s.label()}", "column": source_label, "result": result,
            "changed": f"{count:,}", "examples": "; ".join(examples)}
    return cur, stat, changes, notes, changed


def transform_frame(frame: pl.DataFrame, o: TextOpsOptions, row_offset: int):
    cur, stats, changes, notes, changed = frame, [], [], [], False
    for n, s in enumerate(o.steps, 1):
        cur, stat, ch, ns, did = apply_step(cur, s, n, row_offset)
        stats.append(stat)
        changes += ch
        notes += ns
        changed |= did
    return cur, stats, changes, list(dict.fromkeys(notes)), changed


def _build_factory(src: Path, o: TextOpsOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        ctx.progress(55, "Transforming text…")
        offset = 2 if o.has_header else 1
        result, stats, changes, notes, changed = transform_frame(st.frame, o, offset)
        ctx.check_cancelled()
        detail = None
        if changes:
            detail = pl.DataFrame(changes[:MAX_CHANGES_SHOWN], schema={
                "Step": pl.String, "Column": pl.String, "Row": pl.Int64, "Before": pl.String, "After": pl.String})
            if len(changes) >= MAX_CHANGES_SHOWN:
                notes.append(f"Only the first {MAX_CHANGES_SHOWN:,} changed cells are listed; all are applied.")
        total = sum(int(x["changed"].replace(",", "")) for x in stats)
        summary = (f"{len(o.steps)} step(s) • {total:,} cell(s) changed or filled • {result.width} column(s) • "
                   f"{st.frame.height:,} row(s)")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, changed,
                       stats, warnings + notes, summary, detail)
    return build


def plan_textops(source: str | Path, options: TextOpsOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = TextOpsOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    return t.make_plan("textops", "text", [src], o, _build_factory(src, o), ctx,
                       "Nothing would change: the text already looks like this and no column would be added.")


def plan_job(ctx: JobContext, source: str | Path, options: TextOpsOptions) -> JobResult:
    return t.plan_result(plan_textops(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_textops(ctx: JobContext, source: str | Path, options: TextOpsOptions) -> JobResult:
    plan = plan_textops(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
