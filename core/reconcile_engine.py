"""Excel Reconciliation (no Qt imports): match two sources (A and B) on keys and compare amounts with a tolerance.

Typical use: a ledger (A) against a bank statement (B). Records are matched by KEY columns; the key columns of A and
B are paired by position (`keys_a[i]` ↔ `keys_b[i]`) and may have different names. Amount columns are paired the same
way (`amounts_a[i]` ↔ `amounts_b[i]`).

  matched      key in A and B and every amount pair equal within the tolerance
  differences  key in A and B but at least one amount pair differs by more than the tolerance
  only in A    key missing from B (the full A records)          only in B    key missing from A (the full B records)

Amounts: numbers are used as they are; text such as "1,250.50", "$40", "(100)" or "25-" is read as a number. Cells that
cannot be read count as zero and are reported. Several records with the same key (e.g. split payments) are SUMMED per
key by default (`duplicate_keys="sum"`; the report shows how many records each side had) or stop the run ("error").
Tolerance: two amounts are equal when |A - B| <= max(`tolerance`, `tolerance_pct`% of the larger absolute amount).
Key normalisation: spaces trimmed (`trim`), case ignored (`ignore_case`), 1 = 1.0.

The plan computes everything (counts, totals, previews) and writes nothing. The report is a NEW workbook: Summary,
Matched, Differences, Only in A, Only in B. Sources are never modified; both worksheets are held in memory.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.compare_engine import _text_expr
from core.excel_writer import WriteError, write_workbook
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult

TableOpConfigError = t.TableOpConfigError
DUP_MODES = ("sum", "error")
PREVIEW_ROWS = 200


class ReconcileConfigError(t.TableOpConfigError):
    pass


class ReconcileError(t.TableOpError):
    pass


@dataclass
class ReconcileOptions:
    keys_a: list[str] = field(default_factory=list)
    keys_b: list[str] = field(default_factory=list)
    amounts_a: list[str] = field(default_factory=list)
    amounts_b: list[str] = field(default_factory=list)
    sheet_a: str | None = None
    sheet_b: str | None = None
    has_header: bool = True
    trim: bool = True
    ignore_case: bool = False
    tolerance: float = 0.01
    tolerance_pct: float = 0.0
    duplicate_keys: str = "sum"
    output_dir: str = ""
    output_name: str = ""
    overwrite: str = "rename"
    output_format: str = "xlsx"
    keep_other_sheets: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ReconcileOptions":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def validate_options(o: ReconcileOptions) -> None:
    if not o.keys_a or len(o.keys_a) != len(o.keys_b):
        raise ReconcileConfigError("Choose the key column(s) of source A and the matching key column(s) of B "
                                   "(the same number on both sides).")
    if not o.amounts_a or len(o.amounts_a) != len(o.amounts_b):
        raise ReconcileConfigError("Choose the amount column(s) of source A and the matching amount column(s) of B "
                                   "(the same number on both sides).")
    if o.duplicate_keys not in DUP_MODES:
        raise ReconcileConfigError("Duplicate keys must be sum or error.")
    if o.tolerance < 0 or o.tolerance_pct < 0:
        raise ReconcileConfigError("Tolerances cannot be negative.")
    if o.overwrite not in t.POLICIES:
        raise ReconcileConfigError("The overwrite option must be rename, overwrite or error.")
    if not (o.output_dir or "").strip():
        raise ReconcileConfigError("Choose an output folder.")


# --------------------------------------------------------------------------- amounts
def parse_amount_series(s: pl.Series) -> tuple[pl.Series, int]:
    """Numbers from numbers or text; returns (floats, unreadable cell count)."""
    if s.dtype.is_numeric():
        return s.cast(pl.Float64), 0
    if s.dtype == pl.Boolean:
        return s.cast(pl.Float64), 0
    text = s.cast(pl.String).str.strip_chars()
    text = pl.select(pl.when(text == "").then(None).otherwise(text)).to_series()
    neg_paren = text.str.contains(r"^\(.*\)$").fill_null(False)
    cleaned = text.str.replace_all(r"[()$€£¥,\s]", "")
    trailing = cleaned.str.contains(r"-$").fill_null(False)
    cleaned = pl.select(pl.when(trailing).then(pl.lit("-") + cleaned.str.strip_chars_end("-")).otherwise(cleaned)
                        ).to_series()
    value = cleaned.cast(pl.Float64, strict=False)
    value = pl.select(pl.when(neg_paren).then(-value.abs()).otherwise(value)).to_series()
    bad = int((value.is_null() & text.is_not_null()).sum())
    return value, bad


# --------------------------------------------------------------------------- reconciliation
@dataclass
class ReconData:
    tables: dict[str, pl.DataFrame]
    counts: dict[str, int]
    totals: list[dict]
    notes: list[str]


def _resolve(frame: pl.DataFrame, names: list[str], side: str) -> list[str]:
    out = []
    for n in names:
        try:
            out.append(t.find_column(frame, n))
        except t.TableOpConfigError as exc:
            raise ReconcileConfigError(f"Source {side}: {exc}") from exc
    return out


def _group(frame: pl.DataFrame, keys: list[str], amounts: list[str], o: ReconcileOptions, side: str,
           notes: list[str]) -> tuple[pl.DataFrame, int]:
    """One row per key: display key values, summed amounts (a0, a1 …) and the record count `n`."""
    cols = [parse_amount_series(frame[a]) for a in amounts]
    bad = sum(b for _, b in cols)
    if bad:
        notes.append(f"Source {side}: {bad:,} amount cell(s) could not be read as numbers and count as zero.")
    work = frame.select(
        pl.concat_str([_text_expr(k, frame.schema[k], o).fill_null("") for k in keys], separator="\x1f").alias("__key"),
        *[pl.col(k).cast(pl.String).fill_null("").alias(f"k{j}") for j, k in enumerate(keys)])
    work = work.with_columns([s.fill_null(0.0).alias(f"a{i}") for i, (s, _) in enumerate(cols)])
    dup = work.filter(work["__key"].is_duplicated())
    if dup.height and o.duplicate_keys == "error":
        g = dup.group_by("__key", maintain_order=True).agg(pl.len().alias("n"), pl.col("k0").first())
        shown = "; ".join(f"{r['k0']} ({r['n']}×)" for r in g.head(5).to_dicts())
        raise ReconcileConfigError(
            f"Source {side} has {g.height:,} key value(s) on more than one record, e.g. {shown}. "
            "Choose to sum the amounts of records with the same key, or use other key columns.")
    grouped = work.group_by("__key", maintain_order=True).agg(
        *[pl.col(f"k{j}").first() for j in range(len(keys))],
        *[pl.col(f"a{i}").sum() for i in range(len(amounts))], pl.len().alias("n"))
    if dup.height:
        notes.append(f"Source {side}: {dup['__key'].n_unique():,} key(s) have several records; their amounts were summed.")
    return grouped, bad


def reconcile_frames(a: pl.DataFrame, b: pl.DataFrame, o: ReconcileOptions) -> ReconData:
    notes: list[str] = []
    ka, kb = _resolve(a, o.keys_a, "A"), _resolve(b, o.keys_b, "B")
    ma, mb = _resolve(a, o.amounts_a, "A"), _resolve(b, o.amounts_b, "B")
    ga, _ = _group(a, ka, ma, o, "A", notes)
    gb, _ = _group(b, kb, mb, o, "B", notes)
    nk, na = len(ka), len(ma)
    kcols = [f"k{j}" for j in range(nk)]

    both = ga.join(gb, on="__key", how="inner", suffix="_b", maintain_order="left")
    # per pair: A, B, difference, equal?
    exprs = []
    for i in range(na):
        x, y = pl.col(f"a{i}"), pl.col(f"a{i}_b")
        diff = (x - y)
        limit = pl.max_horizontal(pl.lit(o.tolerance), (pl.max_horizontal(x.abs(), y.abs()) * (o.tolerance_pct / 100)))
        exprs += [diff.alias(f"d{i}"), (diff.abs() <= limit + 1e-9).alias(f"ok{i}")]
    both = both.with_columns(exprs)
    all_ok = pl.all_horizontal([pl.col(f"ok{i}") for i in range(na)])
    names_expr = pl.concat_list([pl.when(~pl.col(f"ok{i}")).then(pl.lit(f"{ma[i]} / {mb[i]}" if ma[i] != mb[i] else ma[i]))
                                 for i in range(na)]).list.drop_nulls().list.join(", ")

    def layout(df: pl.DataFrame, with_status: bool) -> pl.DataFrame:
        cols = [pl.col(f"k{j}").alias(ka[j]) for j in range(nk)]
        for i in range(na):
            cols += [pl.col(f"a{i}").alias(f"{ma[i]} (A)"), pl.col(f"a{i}_b").alias(f"{mb[i]} (B)"),
                     pl.col(f"d{i}").alias(f"Difference {ma[i]}")]
        cols += [pl.col("n").alias("Records A"), pl.col("n_b").alias("Records B")]
        if with_status:
            cols.append(names_expr.alias("Differs In"))
        return df.select(cols)

    matched = both.filter(all_ok)
    diff_rows = both.filter(~all_ok)
    matched_t, diff_t = layout(matched, False), layout(diff_rows, True)
    # full records of the unmatched sides
    a_keys = a.select(pl.concat_str([_text_expr(k, a.schema[k], o).fill_null("") for k in ka],
                                    separator="\x1f").alias("__key"))["__key"]
    b_keys = b.select(pl.concat_str([_text_expr(k, b.schema[k], o).fill_null("") for k in kb],
                                    separator="\x1f").alias("__key"))["__key"]
    keys_in_b = set(gb["__key"].to_list())
    keys_in_a = set(ga["__key"].to_list())
    only_a = a.filter(pl.Series([k not in keys_in_b for k in a_keys.to_list()], dtype=pl.Boolean)) if a.height else a
    only_b = b.filter(pl.Series([k not in keys_in_a for k in b_keys.to_list()], dtype=pl.Boolean)) if b.height else b

    totals = []
    for i in range(na):
        ta, tb = float(ga[f"a{i}"].sum() or 0.0), float(gb[f"a{i}"].sum() or 0.0)
        totals.append({"amount": ma[i] if ma[i] == mb[i] else f"{ma[i]} / {mb[i]}", "total_a": ta, "total_b": tb,
                       "difference": ta - tb,
                       "matched_a": float(matched[f"a{i}"].sum() or 0.0), "matched_b": float(matched[f"a{i}_b"].sum() or 0.0),
                       "differing_net": float(diff_rows[f"d{i}"].sum() or 0.0),
                       "only_a": float(ga.join(gb.select("__key"), on="__key", how="anti")[f"a{i}"].sum() or 0.0),
                       "only_b": float(gb.join(ga.select("__key"), on="__key", how="anti")[f"a{i}"].sum() or 0.0)})
    counts = {"records_a": a.height, "records_b": b.height, "keys_a": ga.height, "keys_b": gb.height,
              "matched": matched.height, "differences": diff_rows.height,
              "only_a": only_a.height, "only_b": only_b.height, "amount_pairs": na}
    # make the unmatched tables: records only (their key counts equal group counts)
    counts["only_a_keys"] = ga.join(gb.select("__key"), on="__key", how="anti").height
    counts["only_b_keys"] = gb.join(ga.select("__key"), on="__key", how="anti").height
    return ReconData({"Matched": matched_t, "Differences": diff_t, "Only in A": only_a, "Only in B": only_b},
                     counts, totals, notes)


def _fmt(x: float) -> str:
    return f"{x:,.2f}"


def _summary_frame(pa: Path, pb: Path, sa: str, sb: str, o: ReconcileOptions, d: ReconData) -> pl.DataFrame:
    c = d.counts
    rows = [("Source A", f"{pa.name} [{sa}]"), ("Source B", f"{pb.name} [{sb}]"),
            ("Keys A ↔ B", "; ".join(f"{x} ↔ {y}" for x, y in zip(o.keys_a, o.keys_b))),
            ("Amounts A ↔ B", "; ".join(f"{x} ↔ {y}" for x, y in zip(o.amounts_a, o.amounts_b))),
            ("Tolerance", f"{o.tolerance} or {o.tolerance_pct}%"),
            ("Records A / B", f"{c['records_a']:,} / {c['records_b']:,}"),
            ("Keys A / B", f"{c['keys_a']:,} / {c['keys_b']:,}"),
            ("Matched keys", f"{c['matched']:,}"), ("Keys with differences", f"{c['differences']:,}"),
            ("Only in A (records)", f"{c['only_a']:,}"), ("Only in B (records)", f"{c['only_b']:,}")]
    for tt in d.totals:
        n = tt["amount"]
        rows += [(f"{n}: total A", _fmt(tt["total_a"])), (f"{n}: total B", _fmt(tt["total_b"])),
                 (f"{n}: A minus B", _fmt(tt["difference"])), (f"{n}: differing keys, net", _fmt(tt["differing_net"])),
                 (f"{n}: only in A", _fmt(tt["only_a"])), (f"{n}: only in B", _fmt(tt["only_b"]))]
    rows += [("Note", n) for n in d.notes]
    return pl.DataFrame({"Item": [r[0] for r in rows], "Value": [r[1] for r in rows]})


@dataclass
class ReconcilePlan:
    path_a: Path
    path_b: Path
    options: ReconcileOptions
    sheet_a: str
    sheet_b: str
    counts: dict[str, int]
    totals: list[dict]
    output_path: Path
    warnings: list[str] = field(default_factory=list)
    conflict: bool = False
    previews: dict[str, pl.DataFrame] = field(default_factory=dict)
    fingerprints: dict[str, tuple[int, float]] = field(default_factory=dict)
    _data: ReconData | None = field(default=None, repr=False)
    _summary: pl.DataFrame | None = field(default=None, repr=False)

    @property
    def sources(self) -> list[Path]:
        return [self.path_a, self.path_b]

    @property
    def can_run(self) -> bool:
        return not self.conflict

    @property
    def fully_reconciled(self) -> bool:
        c = self.counts
        return c["differences"] == c["only_a"] == c["only_b"] == 0

    def summary(self) -> str:
        c = self.counts
        return (f"{c['matched']:,} matched • {c['differences']:,} with differences • {c['only_a']:,} only in A • "
                f"{c['only_b']:,} only in B")

    def stat_rows(self) -> list[dict]:
        c = self.counts
        rows = [{"category": "Matched keys", "count": f"{c['matched']:,}", "amount": "", "note": "all amounts within tolerance"},
                {"category": "Keys with differences", "count": f"{c['differences']:,}",
                 "amount": ", ".join(_fmt(x["differing_net"]) for x in self.totals), "note": "net difference A − B"},
                {"category": "Only in A", "count": f"{c['only_a']:,}",
                 "amount": ", ".join(_fmt(x["only_a"]) for x in self.totals), "note": "records, amount of keys"},
                {"category": "Only in B", "count": f"{c['only_b']:,}",
                 "amount": ", ".join(_fmt(x["only_b"]) for x in self.totals), "note": "records, amount of keys"}]
        for x in self.totals:
            rows.append({"category": f"Total {x['amount']}", "count": "",
                         "amount": f"A {_fmt(x['total_a'])}  |  B {_fmt(x['total_b'])}",
                         "note": f"A − B = {_fmt(x['difference'])}"})
        return rows

    def release(self) -> None:
        self._data = None
        self._summary = None


@dataclass
class ReconcileResult:
    path: str
    counts: dict[str, int]
    warnings: list[str]


def _compute(ctx: JobContext, pa: Path, pb: Path, o: ReconcileOptions):
    warnings: list[str] = []
    a = t.open_source(pa, o, ctx, warnings, sheet=o.sheet_a, keep_others=False, lo=5, hi=25)
    b = t.open_source(pb, o, ctx, warnings, sheet=o.sheet_b, keep_others=False, lo=30, hi=50)
    ctx.progress(60, "Reconciling…")
    data = reconcile_frames(a.frame, b.frame, o)
    ctx.check_cancelled()
    return a, b, data, warnings


def plan_reconcile(source_a: str | Path, source_b: str | Path, options: ReconcileOptions,
                   ctx: JobContext | None = None) -> ReconcilePlan:
    ctx = ctx or JobContext()
    pa, pb = t.check_source(source_a), t.check_source(source_b)
    o = ReconcileOptions.from_dict(options.to_dict())
    validate_options(o)
    out_dir = Path(o.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise ReconcileConfigError(f"The output location is a file, not a folder: {out_dir}")
    a, b, data, warnings = _compute(ctx, pa, pb, o)
    base = sanitize_filename(o.output_name.strip() or f"reconciliation_{pa.stem}_vs_{pb.stem}")
    target = out_dir / f"{base}.xlsx"
    conflict = o.overwrite == "error" and target.exists()
    final = resolve_output_path(target, "rename" if o.overwrite == "error" else o.overwrite, [pa, pb])
    warnings += data.notes
    if conflict:
        warnings.append(f"{target.name} already exists and the overwrite option is 'stop'.")
    plan = ReconcilePlan(pa, pb, o, a.sheet, b.sheet, data.counts, data.totals, final, warnings, conflict,
                         {k: v.head(PREVIEW_ROWS) for k, v in data.tables.items()}, t._fingerprint([pa, pb]))
    if plan.fully_reconciled:
        plan.warnings.append("Everything reconciles: no differences and no unmatched records.")
    plan._data, plan._summary = data, _summary_frame(pa, pb, a.sheet, b.sheet, o, data)
    return plan


def plan_job(ctx: JobContext, source_a: str | Path, source_b: str | Path, options: ReconcileOptions) -> JobResult:
    plan = plan_reconcile(source_a, source_b, options, ctx)
    ctx.progress(100, "Plan ready")
    return JobResult(records=plan.counts["records_a"] + plan.counts["records_b"], summary=plan.summary(), data=plan)


def execute_reconcile(ctx: JobContext, plan: ReconcilePlan) -> JobResult:
    o = plan.options
    if plan.conflict:
        raise FileExistsError(f"{plan.output_path.name} already exists.")
    data, summary = plan._data, plan._summary
    if data is None:
        for p, (size, mtime) in plan.fingerprints.items():
            st = Path(p).stat()
            if (st.st_size, st.st_mtime) != (size, mtime):
                raise ReconcileError("A source file changed after the plan was made. Create the plan again.")
        a, b, data, _ = _compute(ctx, plan.path_a, plan.path_b, o)
        if data.counts != plan.counts:
            raise ReconcileError("The source data no longer matches the plan. Create the plan again.")
        summary = _summary_frame(plan.path_a, plan.path_b, a.sheet, b.sheet, o, data)
    ctx.check_cancelled()
    ctx.progress(90, "Writing the report…")
    try:
        res = write_workbook({"Summary": summary, **data.tables}, plan.output_path,
                             policy="overwrite" if o.overwrite == "overwrite" else "rename",
                             protected=plan.sources, header=True, ctx=ctx)
    except WriteError as exc:
        raise ReconcileError(str(exc)) from exc
    ctx.progress(100, "Done")
    c = plan.counts
    return JobResult(records=c["matched"] + c["differences"] + c["only_a"] + c["only_b"],
                     output_files=[str(res.path)], summary=f"{plan.summary()} → {Path(res.path).name}",
                     data=ReconcileResult(str(res.path), dict(c), list(plan.warnings) + list(res.warnings)))


execute_job = execute_reconcile


def run_reconcile(ctx: JobContext, source_a: str | Path, source_b: str | Path, options: ReconcileOptions) -> JobResult:
    plan = plan_reconcile(source_a, source_b, options, ctx)
    try:
        return execute_reconcile(ctx, plan)
    finally:
        plan.release()
