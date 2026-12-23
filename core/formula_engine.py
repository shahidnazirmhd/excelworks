"""Formula Operations (no Qt imports): calculated columns for one worksheet. Output is a NEW file (core/table_ops.py).

Steps (`FormulaStep.op`), run in order (a step sees the columns of earlier steps):

  expression  `formula` -> new column `target` (required). A small, safe spreadsheet-like language:
                [Column]  "text"  123  TRUE/FALSE    + - * / ^ ( )    = <> > >= < <=    AND OR NOT    & (join text)
                IF(test, then, else)   ROUND(x, digits)   ABS  SQRT  FLOOR  CEILING  MOD(a, b)
                SUM(a, b, …)  AVERAGE(…)  MIN(…)  MAX(…)   (per row, empty values ignored)
                COALESCE(a, b, …)  ISBLANK(x)  CONTAINS(text, part)  STARTSWITH(text, part)  ENDSWITH(text, part)
  condition   `rules` (column, operator, value, result) checked top to bottom, first match wins, else `else_value`.
              Operators: = <> > >= < <= contains begins ends empty not_empty. Values/results: 12, text, [Column];
              put text in "quotes" to force text for something that looks like a number.
  round       `column`, `digits` (negative rounds to tens, hundreds …), `mode` round (half away from zero, like Excel)
              | floor | ceiling | truncate. Default: in place.
  percent     `mode` of_total (share of the column total) | of_column (column / column2) | change (from column to
              column2), as percent; `digits` decimals (negative = no rounding). Default name: "<column> %".
  running     `mode` sum | count | average | min | max, running down the rows; `group_by` restarts per group value.

Numbers stored as text ("1,250", "$7", "(40)") are read as numbers inside arithmetic. A non-empty cell that cannot be read
as a number, and a division by zero, give an empty result and are listed as problems (`on_error` blank) or block the plan
("stop"). Empty cells give empty results. Results are rounded to 12 decimals to hide floating point noise (0.1 + 0.2 =
0.3), and results that are all whole numbers become whole numbers.

Result column: `target` (empty: in place for round, an automatic name otherwise). A new name is inserted after the last column
the step used; an existing name replaces that column (reported). If nothing changes, Export is disabled.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult
from core.textops_engine import as_text
from core.typeconv_engine import TypeConvOptions, _blank_text, _to_datetime, _to_float

TableOpConfigError = t.TableOpConfigError
OPS = ("expression", "condition", "round", "percent", "running")
ROUND_MODES = ("round", "floor", "ceiling", "truncate")
PERCENT_MODES = ("of_total", "of_column", "change")
RUNNING_MODES = ("sum", "count", "average", "min", "max")
OPERATORS = ("=", "<>", ">", ">=", "<", "<=", "contains", "begins", "ends", "empty", "not_empty")
MAX_ROWS_SHOWN = 5000
_NUM = TypeConvOptions()


class FormulaConfigError(t.TableOpConfigError):
    pass


@dataclass
class Rule:
    column: str = ""
    operator: str = "="
    value: str = ""
    result: str = ""


@dataclass
class FormulaStep:
    op: str
    target: str = ""
    formula: str = ""
    column: str = ""
    column2: str = ""
    mode: str = ""
    digits: int = 0
    group_by: str = ""
    rules: list[Rule] = field(default_factory=list)
    else_value: str = ""

    def label(self) -> str:
        return {"expression": "Formula", "condition": "Conditional value", "round": f"Round ({self.mode or 'round'})",
                "percent": f"Percent ({self.mode or 'of_total'})", "running": f"Running {self.mode or 'sum'}"}[self.op]


@dataclass
class FormulaOptions(t.CommonOptions):
    steps: list[FormulaStep] = field(default_factory=list)
    on_error: str = "blank"                 # blank | stop

    @classmethod
    def _convert(cls, d: dict) -> dict:
        steps = []
        for s in d.get("steps", []):
            if not isinstance(s, FormulaStep):
                s = dict(s)
                s["rules"] = [r if isinstance(r, Rule) else Rule(**r) for r in s.get("rules", [])]
                s = FormulaStep(**s)
            steps.append(s)
        d["steps"] = steps
        return d


# --------------------------------------------------------------------------- parser
_TOKEN = re.compile(r"""\s*(?:(?P<num>\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+)|(?P<str>"(?:[^"]|"")*")|(?P<col>\[[^\]]+\])|
    (?P<name>[A-Za-z_][A-Za-z_0-9.]*)|(?P<op><>|!=|>=|<=|[-+*/^()=<>&,]))""", re.X)
FUNCTIONS = {"IF": (2, 3), "ROUND": (1, 2), "ABS": (1, 1), "SQRT": (1, 1), "FLOOR": (1, 1), "CEILING": (1, 1),
             "MOD": (2, 2), "SUM": (1, 50), "AVERAGE": (1, 50), "MIN": (1, 50), "MAX": (1, 50),
             "COALESCE": (1, 50), "ISBLANK": (1, 1), "CONTAINS": (2, 2), "STARTSWITH": (2, 2), "ENDSWITH": (2, 2)}


def tokenize(text: str) -> list[tuple[str, str, int]]:
    out, pos = [], 0
    text = text.rstrip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise FormulaConfigError(f"Unexpected character '{text[pos:].strip()[:1]}' at position {pos + 1}.")
        kind = m.lastgroup
        out.append((kind, m.group(kind), m.start(kind)))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, text: str):
        self.toks = tokenize(text)
        self.i = 0

    def peek(self, *vals: str) -> bool:
        if self.i >= len(self.toks):
            return False
        k, v, _ = self.toks[self.i]
        return (k in ("op", "name")) and (v.upper() in vals if k == "name" else v in vals)

    def take(self):
        tok = self.toks[self.i]
        self.i += 1
        return tok

    def expect(self, val: str):
        if not self.peek(val):
            where = self.toks[self.i][2] + 1 if self.i < len(self.toks) else "the end"
            raise FormulaConfigError(f"Expected '{val}' at position {where}." if self.i < len(self.toks)
                                     else f"The formula ends too early: expected '{val}'.")
        self.take()

    def parse(self):
        if not self.toks:
            raise FormulaConfigError("Enter a formula.")
        node = self.or_()
        if self.i < len(self.toks):
            raise FormulaConfigError(f"Unexpected '{self.toks[self.i][1]}' at position {self.toks[self.i][2] + 1}.")
        return node

    def or_(self):
        node = self.and_()
        while self.peek("OR"):
            self.take()
            node = ("bin", "OR", node, self.and_())
        return node

    def and_(self):
        node = self.not_()
        while self.peek("AND"):
            self.take()
            node = ("bin", "AND", node, self.not_())
        return node

    def not_(self):
        if self.peek("NOT"):
            self.take()
            return ("un", "NOT", self.not_())
        return self.compare()

    def compare(self):
        node = self.concat()
        if self.peek("=", "<>", "!=", ">", ">=", "<", "<="):
            op = self.take()[1]
            node = ("bin", "<>" if op == "!=" else op, node, self.concat())
        return node

    def concat(self):
        node = self.add()
        while self.peek("&"):
            self.take()
            node = ("bin", "&", node, self.add())
        return node

    def add(self):
        node = self.mul()
        while self.peek("+", "-"):
            node = ("bin", self.take()[1], node, self.mul())
        return node

    def mul(self):
        node = self.unary()
        while self.peek("*", "/"):
            node = ("bin", self.take()[1], node, self.unary())
        return node

    def unary(self):
        if self.peek("-"):
            self.take()
            return ("un", "-", self.unary())
        if self.peek("+"):
            self.take()
            return self.unary()
        return self.power()

    def power(self):
        node = self.primary()
        if self.peek("^"):
            self.take()
            return ("bin", "^", node, self.unary())              # right associative
        return node

    def primary(self):
        if self.i >= len(self.toks):
            raise FormulaConfigError("The formula ends too early.")
        kind, val, pos = self.take()
        if kind == "num":
            return ("num", float(val))
        if kind == "str":
            return ("str", val[1:-1].replace('""', '"'))
        if kind == "col":
            return ("col", val[1:-1].strip())
        if kind == "name":
            up = val.upper()
            if up in ("TRUE", "FALSE"):
                return ("bool", up == "TRUE")
            if not self.peek("("):
                raise FormulaConfigError(f"'{val}' at position {pos + 1} is not understood. Write column names in "
                                         "[square brackets] and text in \"quotes\".")
            if up not in FUNCTIONS:
                raise FormulaConfigError(f"Unknown function '{val}'. Available: {', '.join(sorted(FUNCTIONS))}.")
            self.take()
            args = []
            if not self.peek(")"):
                args.append(self.or_())
                while self.peek(","):
                    self.take()
                    args.append(self.or_())
            self.expect(")")
            lo, hi = FUNCTIONS[up]
            if not lo <= len(args) <= hi:
                raise FormulaConfigError(f"{up} needs {lo if lo == hi else f'{lo} to {hi}'} value(s), not {len(args)}.")
            return ("call", up, args)
        if val == "(":
            node = self.or_()
            self.expect(")")
            return node
        raise FormulaConfigError(f"Unexpected '{val}' at position {pos + 1}.")


def parse_formula(text: str):
    return _Parser(text or "").parse()


def columns_in(node) -> list[str]:
    if node[0] == "col":
        return [node[1]]
    if node[0] == "bin":
        return columns_in(node[2]) + columns_in(node[3])
    if node[0] == "un":
        return columns_in(node[2])
    if node[0] == "call":
        return [c for a in node[2] for c in columns_in(a)]
    return []


def parse_value(text: str):
    """A rule value or result typed by a person: [Column], "quoted text", a number, or plain text."""
    v = text.strip()
    if len(v) >= 3 and v.startswith("[") and v.endswith("]"):
        return ("col", v[1:-1].strip())
    if len(v) >= 2 and v.startswith('"') and v.endswith('"'):
        return ("str", v[1:-1].replace('""', '"'))
    try:
        if v and re.fullmatch(r"[-+]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", v):
            return ("num", float(v))
    except ValueError:
        pass
    return ("str", text)


def condition_tree(step: FormulaStep):
    node = parse_value(step.else_value) if step.else_value.strip() else ("blank",)
    for r in reversed(step.rules):
        col = ("col", r.column.strip())
        val = parse_value(r.value)
        cond = {"contains": ("call", "CONTAINS", [col, val]), "begins": ("call", "STARTSWITH", [col, val]),
                "ends": ("call", "ENDSWITH", [col, val]), "empty": ("call", "ISBLANK", [col]),
                "not_empty": ("un", "NOT", ("call", "ISBLANK", [col]))}.get(r.operator) or \
               ("bin", r.operator, col, val)
        res = parse_value(r.result) if r.result.strip() else ("blank",)
        node = ("call", "IF", [cond, res, node])
    return node


# --------------------------------------------------------------------------- evaluation
@dataclass
class V:
    s: pl.Series
    col: str | None = None


class Evaluator:
    def __init__(self, frame: pl.DataFrame):
        self.frame = frame
        self.n = frame.height
        self.bad: dict[str, pl.Series] = {}            # column -> cells that are not numbers
        self.div0 = pl.Series([False] * self.n)
        self.used: list[str] = []

    # ---- helpers
    def lit(self, value, dtype) -> pl.Series:
        return pl.Series([value] * self.n, dtype=dtype)

    def num(self, v: V) -> pl.Series:
        s = v.s
        if s.dtype in (pl.Date, pl.Datetime):
            raise FormulaConfigError(f"Column '{v.col or 'value'}' holds dates and cannot be used in a calculation. "
                                     "Use Date Transformation to get a number (year, days between …).")
        if s.dtype == pl.String:
            out = _to_float(s, _NUM)
            if v.col:
                had = _blank_text(s).is_not_null()
                bad = had & out.is_null()
                self.bad[v.col] = bad if v.col not in self.bad else (self.bad[v.col] | bad)
            return out
        if s.dtype == pl.Null:
            return s.cast(pl.Float64)
        return pl.select(pl.when(s.cast(pl.Float64).is_finite()).then(s.cast(pl.Float64))).to_series()

    def text(self, v: V) -> pl.Series:
        return as_text(v.s)

    def norm(self, s: pl.Series) -> pl.Series:
        return _blank_text(as_text(s)).str.to_lowercase()

    def bool_(self, v: V) -> pl.Series:
        if v.s.dtype == pl.Boolean:
            return v.s.fill_null(False)
        raise FormulaConfigError("A test such as [Score] >= 50 is needed here (a condition, not a value).")

    # ---- nodes
    def eval(self, node) -> V:
        kind = node[0]
        if kind == "num":
            return V(self.lit(node[1], pl.Float64))
        if kind == "str":
            return V(self.lit(node[1], pl.String))
        if kind == "bool":
            return V(self.lit(node[1], pl.Boolean))
        if kind == "blank":
            return V(self.lit(None, pl.String))
        if kind == "col":
            name = t.find_column(self.frame, node[1])
            if name not in self.used:
                self.used.append(name)
            return V(self.frame[name], name)
        if kind == "un":
            x = self.eval(node[2])
            if node[1] == "NOT":
                return V(~self.bool_(x))
            return V(-self.num(x))
        if kind == "bin":
            return self.binary(node[1], self.eval(node[2]), self.eval(node[3]))
        return self.call(node[1], node[2])

    def binary(self, op: str, a: V, b: V) -> V:
        if op in ("AND", "OR"):
            x, y = self.bool_(a), self.bool_(b)
            return V(x & y if op == "AND" else x | y)
        if op == "&":
            x, y = self.text(a).fill_null(""), self.text(b).fill_null("")
            return V(x + y)
        if op in ("=", "<>", ">", ">=", "<", "<="):
            return V(self.compare(op, a, b))
        x, y = self.num(a), self.num(b)
        if op == "+":
            r = x + y
        elif op == "-":
            r = x - y
        elif op == "*":
            r = x * y
        elif op == "/":
            zero = (y == 0).fill_null(False)
            self.div0 = self.div0 | zero
            r = pl.select(pl.when(zero).then(None).otherwise(x / y)).to_series()
        else:
            r = x.pow(y)
        return V(pl.select(pl.when(r.is_finite()).then(r)).to_series())

    def compare(self, op: str, a: V, b: V) -> pl.Series:
        sa, sb = a.s, b.s
        datelike = (pl.Date, pl.Datetime)
        if sa.dtype in datelike or sb.dtype in datelike:
            conv = TypeConvOptions()
            x = sa.cast(pl.Datetime("us")) if sa.dtype in datelike else _to_datetime(sa, conv)[0]
            y = sb.cast(pl.Datetime("us")) if sb.dtype in datelike else _to_datetime(sb, conv)[0]
        elif sa.dtype == pl.String and sb.dtype == pl.String:
            x, y = self.norm(sa), self.norm(sb)
        else:
            x, y = self.num(V(sa)), self.num(V(sb))
        if op == "=":
            return x.eq_missing(y)
        if op == "<>":
            return x.ne_missing(y)
        r = {">": x > y, ">=": x >= y, "<": x < y, "<=": x <= y}[op]
        return r.fill_null(False)

    def call(self, name: str, args: list) -> V:
        if name == "IF":
            test = self.bool_(self.eval(args[0]))
            a = self.eval(args[1])
            b = self.eval(args[2]) if len(args) > 2 else V(self.lit(None, pl.String))
            sa, sb = a.s, b.s
            numeric = (pl.Float64, pl.Int64, pl.Int32, pl.Float32, pl.Boolean)
            if sa.dtype == pl.Boolean and sb.dtype == pl.Boolean:
                x, y = sa, sb
            elif (sa.dtype in numeric or sa.dtype == pl.Null) and (sb.dtype in numeric or sb.dtype == pl.Null) \
                    and not (sa.dtype == pl.Null and sb.dtype == pl.Null):
                x, y = sa.cast(pl.Float64), sb.cast(pl.Float64)
            else:
                x, y = _empty_null(as_text(sa)), _empty_null(as_text(sb))
            return V(pl.select(pl.when(test).then(x).otherwise(y)).to_series())
        if name in ("ISBLANK",):
            x = self.eval(args[0]).s
            return V(_blank_text(as_text(x)).is_null() if x.dtype == pl.String else x.is_null())
        if name in ("CONTAINS", "STARTSWITH", "ENDSWITH"):
            x, y = self.norm(self.eval(args[0]).s), self.norm(self.eval(args[1]).s)
            fn = {"CONTAINS": lambda p, q: p.str.contains(q, literal=True),
                  "STARTSWITH": lambda p, q: p.str.starts_with(q), "ENDSWITH": lambda p, q: p.str.ends_with(q)}[name]
            return V(fn(x, y).fill_null(False))
        if name == "COALESCE":
            vals = [self.eval(a).s for a in args]
            if all(v.dtype in (pl.Float64, pl.Int64, pl.Null) for v in vals):
                return V(pl.select(pl.coalesce([v.cast(pl.Float64) for v in vals])).to_series())
            return V(pl.select(pl.coalesce([_empty_null(as_text(v)) for v in vals])).to_series())
        nums = [self.num(self.eval(a)) for a in args]
        if name == "ABS":
            return V(nums[0].abs())
        if name == "SQRT":
            neg = (nums[0] < 0).fill_null(False)
            self.div0 = self.div0 | neg
            return V(pl.select(pl.when(neg).then(None).otherwise(nums[0].sqrt())).to_series())
        if name == "FLOOR":
            return V(nums[0].floor())
        if name == "CEILING":
            return V(nums[0].ceil())
        if name == "MOD":
            zero = (nums[1] == 0).fill_null(False)
            self.div0 = self.div0 | zero
            m = pl.select(pl.when(zero).then(None).otherwise(nums[0] - nums[1] * (nums[0] / nums[1]).floor())).to_series()
            return V(m)
        if name == "ROUND":
            digits = int(round(float(nums[1][0]))) if len(nums) > 1 and self.n else 0
            return V(round_series(nums[0], digits, "round"))
        df = pl.DataFrame({f"c{i}": s for i, s in enumerate(nums)})
        cols = [pl.col(c) for c in df.columns]
        expr = {"SUM": pl.sum_horizontal(cols), "MIN": pl.min_horizontal(cols), "MAX": pl.max_horizontal(cols),
                "AVERAGE": pl.sum_horizontal(cols) / pl.sum_horizontal([c.is_not_null().cast(pl.Int64) for c in cols])}[name]
        r = df.select(expr.alias("r"))["r"] if self.n else pl.Series("r", [], dtype=pl.Float64)
        if name == "SUM":                                          # all empty -> empty (sum_horizontal gives 0)
            anyval = df.select(pl.any_horizontal([c.is_not_null() for c in cols]).alias("a"))["a"]
            r = pl.select(pl.when(anyval).then(r)).to_series()
        return V(r.cast(pl.Float64))


def _empty_null(s: pl.Series) -> pl.Series:
    return pl.select(pl.when(s == "").then(None).otherwise(s)).to_series()


def round_series(s: pl.Series, digits: int, mode: str) -> pl.Series:
    f = 10.0 ** digits
    scaled = (s * f).round(9)                                      # hides 1.005 * 100 = 100.49999999999999
    if mode == "round":
        r = scaled.round(0, mode="half_away_from_zero")
    elif mode == "floor":
        r = scaled.floor()
    elif mode == "ceiling":
        r = scaled.ceil()
    else:
        r = pl.select(pl.when(scaled < 0).then(scaled.ceil()).otherwise(scaled.floor())).to_series()
    return r / f


def finalize(s: pl.Series) -> pl.Series:
    """Tidy a result column: hide float noise, whole numbers become integers, empty text becomes empty cells."""
    if s.dtype in (pl.Float64, pl.Float32):
        s = s.cast(pl.Float64)
        s = pl.select(pl.when(s.is_finite()).then(s.round(12) + 0.0)).to_series()      # + 0.0 turns -0.0 into 0.0
        v = s.drop_nulls()
        if v.len() and bool(((v == v.floor()) & (v.abs() < 9e15)).all()):
            return s.cast(pl.Int64)
        return s
    if s.dtype == pl.String:
        return _empty_null(s)
    return s


# --------------------------------------------------------------------------- validation
def validate_step(s: FormulaStep, n: int) -> None:
    p = f"Step {n} ({s.op}): "
    if s.op not in OPS:
        raise FormulaConfigError(f"Step {n}: unknown operation '{s.op}'.")
    if s.op == "expression":
        if not s.target.strip():
            raise FormulaConfigError(p + "enter a name for the new column.")
        try:
            parse_formula(s.formula)
        except FormulaConfigError as exc:
            raise FormulaConfigError(p + str(exc)) from exc
    elif s.op == "condition":
        if not s.target.strip():
            raise FormulaConfigError(p + "enter a name for the new column.")
        if not s.rules:
            raise FormulaConfigError(p + "add at least one rule.")
        for i, r in enumerate(s.rules, 1):
            if not r.column.strip():
                raise FormulaConfigError(p + f"rule {i}: choose a column.")
            if r.operator not in OPERATORS:
                raise FormulaConfigError(p + f"rule {i}: unknown operator '{r.operator}'.")
            if r.operator not in ("empty", "not_empty") and r.value == "":
                raise FormulaConfigError(p + f"rule {i}: enter the value to compare with.")
    else:
        if not s.column.strip():
            raise FormulaConfigError(p + "choose a column.")
    if s.op == "round":
        s.mode = s.mode or "round"
        if s.mode not in ROUND_MODES:
            raise FormulaConfigError(p + f"mode must be one of: {', '.join(ROUND_MODES)}.")
        if not -10 <= s.digits <= 15:
            raise FormulaConfigError(p + "digits must be between -10 and 15.")
    if s.op == "percent":
        s.mode = s.mode or "of_total"
        if s.mode not in PERCENT_MODES:
            raise FormulaConfigError(p + f"mode must be one of: {', '.join(PERCENT_MODES)}.")
        if s.mode != "of_total" and not s.column2.strip():
            raise FormulaConfigError(p + "choose the second column.")
        if s.digits > 15:
            raise FormulaConfigError(p + "digits must be at most 15.")
    if s.op == "running":
        s.mode = s.mode or "sum"
        if s.mode not in RUNNING_MODES:
            raise FormulaConfigError(p + f"mode must be one of: {', '.join(RUNNING_MODES)}.")


def validate_options(o: FormulaOptions) -> None:
    if not o.steps:
        raise FormulaConfigError("Add at least one step.")
    for i, s in enumerate(o.steps, 1):
        validate_step(s, i)
    if o.on_error not in ("blank", "stop"):
        raise FormulaConfigError("On problems must be blank or stop.")


# --------------------------------------------------------------------------- applying steps
def _match(columns: list[str], name: str) -> str | None:
    if name in columns:
        return name
    low = name.strip().lower()
    return next((c for c in columns if c.strip().lower() == low), None)


def _running(vals: pl.Series, group: pl.Series | None, mode: str) -> pl.Series:
    df = pl.DataFrame({"v": vals, "g": group if group is not None else pl.Series([0] * len(vals))})
    seen = pl.col("v").is_not_null().cast(pl.Int64).cum_sum().over("g")
    if mode == "count":
        e = seen
    elif mode == "sum":
        e = pl.when(seen > 0).then(pl.col("v").fill_null(0).cum_sum().over("g"))
    elif mode == "average":
        e = pl.when(seen > 0).then(pl.col("v").fill_null(0).cum_sum().over("g") / seen)
    elif mode == "min":
        e = pl.col("v").cum_min().over("g").fill_null(strategy="forward").over("g")
    else:
        e = pl.col("v").cum_max().over("g").fill_null(strategy="forward").over("g")
    return df.select(e.alias("r"))["r"]


def compute(frame: pl.DataFrame, s: FormulaStep) -> tuple[pl.Series, str, Evaluator, str]:
    """(result series, default target, evaluator, anchor column)."""
    ev = Evaluator(frame)
    if s.op in ("expression", "condition"):
        node = parse_formula(s.formula) if s.op == "expression" else condition_tree(s)
        out = ev.eval(node).s
        if out.dtype == pl.Boolean:
            out = pl.select(pl.when(out).then(pl.lit("TRUE")).otherwise(pl.lit("FALSE"))).to_series()
        anchor = max(ev.used, key=frame.columns.index) if ev.used else frame.columns[-1]
        return finalize(out), s.target.strip(), ev, anchor
    col = t.find_column(frame, s.column)
    x = ev.num(V(frame[col], col))
    ev.used.append(col)
    if s.op == "round":
        return finalize(round_series(x, s.digits, s.mode)), s.target.strip() or col, ev, col
    if s.op == "percent":
        if s.mode == "of_total":
            total = x.sum()
            if not total:
                ev.div0 = pl.Series([bool(len(x))] * len(x))
                out = pl.Series([None] * len(x), dtype=pl.Float64)
            else:
                out = x / total * 100
            anchor, name = col, f"{col} %"
        else:
            c2 = t.find_column(frame, s.column2)
            y = ev.num(V(frame[c2], c2))
            anchor = max([col, c2], key=frame.columns.index)
            if s.mode == "of_column":
                zero = (y == 0).fill_null(False)
                ev.div0 = ev.div0 | zero
                out = pl.select(pl.when(zero).then(None).otherwise(x / y * 100)).to_series()
                name = f"{col} as % of {c2}"
            else:
                zero = (x == 0).fill_null(False)
                ev.div0 = ev.div0 | zero
                out = pl.select(pl.when(zero).then(None).otherwise((y - x) / x.abs() * 100)).to_series()
                name = f"% change {col} to {c2}"
        out = pl.select(pl.when(out.is_finite()).then(out)).to_series()
        if s.digits >= 0:
            out = round_series(out, s.digits, "round")
        return finalize(out), s.target.strip() or name, ev, anchor
    group = None
    if s.group_by.strip():
        g = t.find_column(frame, s.group_by)
        group = as_text(frame[g]).fill_null("")
    return finalize(_running(x, group, s.mode)), s.target.strip() or f"{col} running {s.mode}", ev, col


def apply_step(frame: pl.DataFrame, s: FormulaStep, n: int, row_offset: int):
    out, name, ev, anchor = compute(frame, s)
    notes: list[str] = []
    problems: list[dict] = []
    label = f"{n}. {s.label()}"
    for col, mask in ev.bad.items():
        for i in [i for i, f in enumerate(mask.to_list()) if f]:
            problems.append({"Step": label, "Column": col, "Row": i + row_offset, "Before": str(frame[col][i]),
                             "After": None, "Note": "not a number"})
    div_rows = [i for i, f in enumerate(ev.div0.to_list()) if f]
    for i in div_rows:
        problems.append({"Step": label, "Column": "", "Row": i + row_offset, "Before": None, "After": None,
                         "Note": "division by zero (or square root of a negative number)"})
    order = list(frame.columns)
    existing = _match(order, name)
    cur, changes, examples, count, changed = frame, [], [], 0, False
    if existing:
        old_raw = cur[existing]
        old, new = as_text(old_raw), as_text(out)
        diff = new.ne_missing(old)
        count = int(diff.sum())
        if count:
            changed = True
            if s.op != "round" or existing != name or (s.column.strip().lower() != existing.strip().lower()):
                notes.append(f"Step {n}: the existing column '{existing}' was replaced.")
            if old_raw.dtype == pl.String and out.dtype != pl.String:
                notes.append(f"Step {n}: '{existing}' held text and now holds numbers.")
            idx = [i for i, f in enumerate(diff.to_list()) if f]
            for i in idx[:MAX_ROWS_SHOWN]:
                changes.append({"Step": label, "Column": existing, "Row": i + row_offset, "Before": old[i],
                                "After": new[i], "Note": ""})
            examples = [f"{old[i]} → {new[i]}" for i in idx[:3]]
            cur = cur.with_columns(out.alias(existing))
        result = f"{existing} (in place)"
    else:
        pos = order.index(anchor) + 1 if anchor in order else len(order)
        cur = cur.with_columns(out.alias(name))
        order.insert(pos, name)
        cur = cur.select(order)
        count = int(out.is_not_null().sum())
        changed = True
        examples = [str(v) for v in as_text(out).drop_nulls().head(3).to_list()]
        result = f"{name} (new)"
    stat = {"step": label, "result": result, "formula": s.formula.strip() if s.op == "expression" else
            (f"{len(s.rules)} rule(s)" if s.op == "condition" else s.mode), "changed": f"{count:,}",
            "problems": f"{len({(p['Column'], p['Row']) for p in problems}):,}", "examples": "; ".join(examples)}
    nbad = len({(p["Column"], p["Row"], p["Note"]) for p in problems})
    return cur, stat, changes + problems[:MAX_ROWS_SHOWN], notes, changed, nbad


def transform_frame(frame: pl.DataFrame, o: FormulaOptions, row_offset: int):
    cur, stats, rows, notes, changed = frame, [], [], [], False
    for n, s in enumerate(o.steps, 1):
        cur, stat, r, ns, did, _b = apply_step(cur, s, n, row_offset)
        stats.append(stat)
        rows += r
        notes += ns
        changed |= did
    bad = len({(r["Step"], r["Column"], r["Row"]) for r in rows if r["Note"]})
    return cur, stats, rows, list(dict.fromkeys(notes)), changed, bad


def _build_factory(src: Path, o: FormulaOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        ctx.progress(55, "Calculating…")
        offset = 2 if o.has_header else 1
        try:
            result, stats, rows, notes, changed, bad = transform_frame(st.frame, o, offset)
        except t.TableOpConfigError:
            raise
        except pl.exceptions.PolarsError as exc:
            raise FormulaConfigError(f"The calculation could not be done: {exc}") from exc
        ctx.check_cancelled()
        blocked = ""
        if bad:
            notes.append(f"{bad:,} value(s) could not be calculated (not a number, or division by zero) and give "
                         "empty results.")
            if o.on_error == "stop":
                blocked = f"{bad:,} value(s) could not be calculated. Fix the data or choose empty results."
        detail = None
        if rows:
            detail = pl.DataFrame(rows[:MAX_ROWS_SHOWN], schema={
                "Step": pl.String, "Column": pl.String, "Row": pl.Int64, "Before": pl.String, "After": pl.String,
                "Note": pl.String})
        total = sum(int(x["changed"].replace(",", "")) for x in stats)
        summary = (f"{len(o.steps)} step(s) • {total:,} cell(s) changed or filled • {bad:,} problem value(s) • "
                   f"{result.width} column(s) • {st.frame.height:,} row(s)")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, changed,
                       stats, warnings + notes, summary, detail, blocked)
    return build


def plan_formulas(source: str | Path, options: FormulaOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = FormulaOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    return t.make_plan("formula", "calculated", [src], o, _build_factory(src, o), ctx,
                       "Nothing would change: the results equal the current values and no column would be added.")


def plan_job(ctx: JobContext, source: str | Path, options: FormulaOptions) -> JobResult:
    return t.plan_result(plan_formulas(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_formulas(ctx: JobContext, source: str | Path, options: FormulaOptions) -> JobResult:
    plan = plan_formulas(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
