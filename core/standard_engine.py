"""Data Standardization (no Qt imports): make names, codes and formats consistent in the columns of one worksheet.
Output is a NEW workbook (see core/table_ops.py); the source is never changed.

Steps (`StdStep.kind`), each on one column (`target` empty = in place, otherwise a new column after it):
  mapping   replace variants with a standard value. `mapping` lines: "variant; variant; variant = Standard"
            (a file with two columns "variant, standard" can be added with `mapping_file`). Matching ignores case and
            surrounding spaces; values without a rule stay unchanged.
  cluster   values that differ only in case, spaces or punctuation ("ACME Ltd.", "Acme Ltd", "acme  ltd") become the
            spelling that occurs most often (the first one on a tie)
  name      tidy a name: spaces trimmed and collapsed, Title Case (keeps McDonald, O'Neil, and, of, de, van … small)
  code      upper case, spaces and punctuation removed (`strip_separators`), padded with `pad_char` to `width`
  phone     digits only with a leading +; `country_code` (e.g. 971) is added to numbers that start with one 0; 00 becomes +
  email     trimmed and lower case
  spaces    trimmed, runs of spaces/tabs collapsed, non-breaking spaces and typographic dashes/quotes unified
Empty cells stay empty. XLSX output also gets the worksheet "Changes" (column, before, after, rows).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.excel_reader import FileReadError, read_table
from core.job import JobContext, JobResult
from core.textops_engine import as_text

TableOpConfigError = t.TableOpConfigError
KINDS = ("mapping", "cluster", "name", "code", "phone", "email", "spaces")
SMALL_WORDS = {"and", "of", "the", "de", "del", "da", "di", "van", "von", "der", "den", "la", "le", "el", "bin", "bint",
               "al", "for", "in", "on", "at", "to", "a", "an"}
MAX_CHANGES = 5000


class StandardConfigError(t.TableOpConfigError):
    pass


@dataclass
class StdStep:
    kind: str
    column: str = ""
    target: str = ""
    mapping: str = ""
    mapping_file: str = ""
    mapping_sheet: str | None = None
    strip_separators: bool = True
    width: int = 0
    pad_char: str = "0"
    country_code: str = ""


@dataclass
class StandardOptions(t.CommonOptions):
    steps: list[StdStep] = field(default_factory=list)

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["steps"] = [s if isinstance(s, StdStep) else StdStep(**s) for s in d.get("steps", [])]
        return d


def parse_mapping(text: str) -> dict[str, str]:
    """"a; b = Standard" lines -> {normalised variant: standard}. Raises on a variant with two different standards."""
    rules: dict[str, str] = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        if "=" not in line:
            raise StandardConfigError(f"Mapping line {n} ('{line.strip()[:40]}') needs an '=': variant = Standard.")
        left, _, std = line.rpartition("=")
        std = std.strip()
        if not std:
            raise StandardConfigError(f"Mapping line {n}: the standard value after '=' is empty.")
        for v in left.split(";"):
            key = _key(v)
            if not key:
                continue
            if key in rules and rules[key] != std:
                raise StandardConfigError(f"'{v.strip()}' is mapped to both '{rules[key]}' and '{std}'.")
            rules[key] = std
    return rules


def _key(v: str) -> str:
    return re.sub(r"\s+", " ", v.strip()).lower()


def read_mapping_file(path: str, sheet: str | None, ctx: JobContext, warnings: list[str]) -> dict[str, str]:
    src = t.check_source(path)
    names = t.sheet_names(src)
    try:
        df = read_table(src, t.pick_sheet(names, sheet), has_header=True, ctx=ctx, warnings=warnings)
    except FileReadError as exc:
        raise StandardConfigError(f"Mapping file: {exc}") from exc
    if df.width < 2:
        raise StandardConfigError("The mapping file needs two columns: the variant and the standard value.")
    a, b = as_text(df[df.columns[0]]).to_list(), as_text(df[df.columns[1]]).to_list()
    lines = [f"{x} = {y}" for x, y in zip(a, b) if x and y and x.strip() and y.strip()]
    return parse_mapping("\n".join(l.replace("\n", " ") for l in lines))


def validate_step(s: StdStep, n: int) -> None:
    p = f"Step {n} ({s.kind}): "
    if s.kind not in KINDS:
        raise StandardConfigError(f"Step {n}: unknown kind '{s.kind}'.")
    if not s.column.strip():
        raise StandardConfigError(p + "choose a column.")
    if s.kind == "mapping":
        if not s.mapping.strip() and not s.mapping_file.strip():
            raise StandardConfigError(p + "enter mapping lines or choose a mapping file.")
        if s.mapping.strip():
            parse_mapping(s.mapping)
    if s.kind == "code":
        if not 0 <= s.width <= 100:
            raise StandardConfigError(p + "the width must be between 0 and 100.")
        if s.width and len(s.pad_char) != 1:
            raise StandardConfigError(p + "the pad character must be exactly one character.")
    if s.kind == "phone" and s.country_code and not re.fullmatch(r"\+?\d{1,4}", s.country_code.strip()):
        raise StandardConfigError(p + "the country code must be digits only, e.g. 971.")


def validate_options(o: StandardOptions) -> None:
    if not o.steps:
        raise StandardConfigError("Add at least one step.")
    for i, s in enumerate(o.steps, 1):
        validate_step(s, i)


# --------------------------------------------------------------------------- value functions
def _title_word(w: str, first: bool) -> str:
    low = w.lower()
    if not first and low in SMALL_WORDS:
        return low
    if re.fullmatch(r"mc[a-z]{2,}", low):
        return "Mc" + low[2:].capitalize()
    return "-".join(p[:1].upper() + p[1:] for p in low.split("-")) if "-" in low else \
        re.sub(r"(^|['’])([a-z])", lambda m: m.group(1) + m.group(2).upper(), low)


def tidy_name(v: str) -> str:
    words = re.sub(r"\s+", " ", v.replace("\u00a0", " ")).strip().split(" ")
    return " ".join(_title_word(w, i == 0) for i, w in enumerate(words) if w)


def tidy_spaces(v: str) -> str:
    v = v.replace("\u00a0", " ").replace("\u2007", " ").replace("\u202f", " ")
    v = re.sub(r"[\u2010-\u2015\u2212]", "-", v)
    v = re.sub(r"[\u2018\u2019\u201a]", "'", v)
    v = re.sub(r"[\u201c\u201d\u201e]", '"', v)
    return re.sub(r"\s+", " ", v).strip()


def tidy_phone(v: str, country: str) -> str:
    raw = v.strip()
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return ""
    cc = country.strip().lstrip("+")
    if raw.startswith("+"):
        return "+" + digits
    if digits.startswith("00"):
        return "+" + digits[2:]
    if cc and digits.startswith("0"):
        return "+" + cc + digits[1:]
    if cc and digits.startswith(cc) and len(digits) > len(cc) + 6:
        return "+" + digits
    return digits


def tidy_code(v: str, s: StdStep) -> str:
    out = v.strip().upper()
    if s.strip_separators:
        out = re.sub(r"[\s\-_./\\]+", "", out)
    return out.rjust(s.width, s.pad_char) if s.width else out


def cluster_map(values: list[str]) -> dict[str, str]:
    """value -> most common spelling among values with the same normalised key."""
    groups: dict[str, Counter] = {}
    order: dict[str, list[str]] = {}
    for v in values:
        key = re.sub(r"[\W_]+", "", v.casefold())
        if not key:
            continue
        groups.setdefault(key, Counter())[v.strip()] += 1
        order.setdefault(key, [])
        if v.strip() not in order[key]:
            order[key].append(v.strip())
    best = {}
    for key, c in groups.items():
        top = max(c.values())
        best[key] = next(v for v in order[key] if c[v] == top)
    return {re.sub(r"[\W_]+", "", v.casefold()): best[re.sub(r"[\W_]+", "", v.casefold())] for v in values
            if re.sub(r"[\W_]+", "", v.casefold())}


def standardize_series(text: pl.Series, s: StdStep, rules: dict[str, str]) -> pl.Series:
    vals = text.to_list()
    if s.kind == "mapping":
        out = [rules.get(_key(v), v) if v is not None and v.strip() else v for v in vals]
    elif s.kind == "cluster":
        m = cluster_map([v for v in vals if v is not None])
        out = [m.get(re.sub(r"[\W_]+", "", v.casefold()), v) if v is not None else None for v in vals]
    elif s.kind == "name":
        out = [tidy_name(v) if v is not None and v.strip() else v for v in vals]
    elif s.kind == "code":
        out = [tidy_code(v, s) if v is not None and v.strip() else v for v in vals]
    elif s.kind == "phone":
        out = [(tidy_phone(v, s.country_code) or v) if v is not None and v.strip() else v for v in vals]
    elif s.kind == "email":
        out = [v.strip().lower() if v is not None and v.strip() else v for v in vals]
    else:
        out = [tidy_spaces(v) if v is not None else None for v in vals]
    return pl.Series(out, dtype=pl.String)


def _match(columns: list[str], name: str) -> str | None:
    if name in columns:
        return name
    low = name.strip().lower()
    return next((c for c in columns if c.strip().lower() == low), None)


def standardize_frame(frame: pl.DataFrame, o: StandardOptions, row_offset: int, file_rules: dict[int, dict[str, str]] | None = None):
    """(result, stats, changed-cells detail, changes summary, notes, changed flag)."""
    cur, stats, rows, notes, changed = frame, [], [], [], False
    summary: Counter = Counter()
    file_rules = file_rules or {}
    for n, s in enumerate(o.steps, 1):
        col = t.find_column(cur, s.column)
        rules = {**file_rules.get(n - 1, {}), **(parse_mapping(s.mapping) if s.mapping.strip() else {})}
        old = as_text(cur[col])
        new = standardize_series(old, s, rules)
        name = s.target.strip() or col
        existing = _match(list(cur.columns), name)
        label = f"{n}. {s.kind}"
        diff = new.ne_missing(old)
        count = int(diff.sum())
        if existing:
            if count:
                cur = cur.with_columns(new.alias(existing))
                changed = True
                if existing != col:
                    notes.append(f"Step {n}: the existing column '{existing}' was replaced.")
            result = f"{existing} (in place)"
        else:
            order = list(cur.columns)
            cur = cur.with_columns(new.alias(name))
            order.insert(order.index(col) + 1, name)
            cur = cur.select(order)
            changed = True
            result = f"{name} (new)"
        for i in [i for i, f in enumerate(diff.to_list()) if f]:
            summary[(label, col, old[i], new[i])] += 1
            if len(rows) < MAX_CHANGES:
                rows.append({"Step": label, "Column": col, "Row": i + row_offset, "Before": old[i], "After": new[i]})
        stats.append({"step": label, "result": result, "changed": f"{count:,}",
                      "distinct": f"{len({(old[i], new[i]) for i in range(len(old)) if diff[i]}):,}",
                      "example": next((f"{old[i]} → {new[i]}" for i in range(len(old)) if diff[i]), "")})
    detail = pl.DataFrame(rows, schema={"Step": pl.String, "Column": pl.String, "Row": pl.Int64, "Before": pl.String,
                                        "After": pl.String}) if rows else None
    ch = pl.DataFrame([{"Step": k[0], "Column": k[1], "Before": k[2], "After": k[3], "Rows": v}
                       for k, v in sorted(summary.items(), key=lambda kv: (-kv[1], kv[0][0]))],
                      schema={"Step": pl.String, "Column": pl.String, "Before": pl.String, "After": pl.String,
                              "Rows": pl.Int64}) if summary else \
        pl.DataFrame(schema={"Step": pl.String, "Column": pl.String, "Before": pl.String, "After": pl.String, "Rows": pl.Int64})
    return cur, stats, detail, ch, notes, changed


def _build_factory(src: Path, o: StandardOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        file_rules = {i: read_mapping_file(s.mapping_file, s.mapping_sheet, ctx, warnings)
                      for i, s in enumerate(o.steps) if s.kind == "mapping" and s.mapping_file.strip()}
        ctx.progress(60, "Standardising…")
        result, stats, detail, changes, notes, changed = standardize_frame(st.frame, o, 2 if o.has_header else 1, file_rules)
        ctx.check_cancelled()
        total = sum(int(x["changed"].replace(",", "")) for x in stats)
        summary = f"{len(o.steps)} step(s) • {total:,} cell(s) changed • {changes.height:,} different change(s) • {st.frame.height:,} row(s)"
        extra = {"Changes": changes} if changes.height else {}
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, changed, stats,
                       warnings + notes, summary, detail, "", extra)
    return build


def plan_standard(source: str | Path, options: StandardOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = StandardOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    files = [t.check_source(s.mapping_file) for s in o.steps if s.kind == "mapping" and s.mapping_file.strip()]
    sources = [src] + [f for f in dict.fromkeys(files) if f != src]
    return t.make_plan("standard", "standardized", sources, o, _build_factory(src, o), ctx,
                       "Nothing would change: the values already follow these rules.")


def plan_job(ctx: JobContext, source: str | Path, options: StandardOptions) -> JobResult:
    return t.plan_result(plan_standard(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_standard(ctx: JobContext, source: str | Path, options: StandardOptions) -> JobResult:
    plan = plan_standard(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
