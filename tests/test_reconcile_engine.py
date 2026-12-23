import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import reconcile_engine as re_
from core.job import JobContext, OperationCancelled

LEDGER = pl.DataFrame({"ref": ["A1", "A2", "A3", "A4", "A5"], "amount": [100.0, 200.0, 300.0, 400.0, 500.0],
                       "memo": list("vwxyz")})
BANK = pl.DataFrame({"Reference": ["a1", "A2 ", "A3", "A6"], "Amt": [100.004, 205.0, 300.0, 60.0]})


def wb(tmp_path, name, df):
    p = tmp_path / name
    wr.write_workbook({"S": df}, p, policy="overwrite")
    return p


def opts(tmp_path, **kw):
    base = dict(keys_a=["ref"], keys_b=["Reference"], amounts_a=["amount"], amounts_b=["Amt"],
                output_dir=str(tmp_path / "out"), ignore_case=True)
    base.update(kw)
    return re_.ReconcileOptions(**base)


def plan(tmp_path, a=LEDGER, b=BANK, **kw):
    return re_.plan_reconcile(wb(tmp_path, "a.xlsx", a), wb(tmp_path, "b.xlsx", b), opts(tmp_path, **kw))


def test_matched_differences_unmatched(tmp_path):
    p = plan(tmp_path)
    d = p._data
    assert d.tables["Matched"]["ref"].to_list() == ["A1", "A3"]          # 100.004 within 0.01; case/space ignored
    diff = d.tables["Differences"]
    assert diff["ref"].to_list() == ["A2"] and diff["Difference amount"].to_list() == [-5.0]
    assert diff["Differs In"].to_list() == ["amount / Amt"]
    assert d.tables["Only in A"]["ref"].to_list() == ["A4", "A5"] and d.tables["Only in B"]["Reference"].to_list() == ["A6"]
    c = p.counts
    assert (c["matched"], c["differences"], c["only_a"], c["only_b"]) == (2, 1, 2, 1)
    t = p.totals[0]
    assert t["total_a"] == 1500.0 and t["total_b"] == pytest.approx(665.004) and t["only_a"] == 900.0 and t["only_b"] == 60.0
    assert not p.fully_reconciled and "2 matched" in p.summary()


def test_tolerance_absolute_and_percent(tmp_path):
    p = plan(tmp_path, tolerance=0.0)
    assert p.counts["differences"] == 2                                 # 100.004 now differs
    p = plan(tmp_path, tolerance=0.0, tolerance_pct=3.0)
    assert p.counts["differences"] == 0
    p = plan(tmp_path, tolerance=5.0)
    assert p.counts["differences"] == 0 and p.counts["matched"] == 3    # 205 vs 200 within 5


def test_duplicates_sum_or_error(tmp_path):
    b = pl.DataFrame({"Reference": ["A1", "A1", "A2"], "Amt": [60.0, 40.0, 200.0]})
    p = plan(tmp_path, b=b)
    assert p._data.tables["Matched"]["Records B"].to_list() == [2, 1]
    assert p._data.tables["Matched"]["ref"].to_list() == ["A1", "A2"] and any("summed" in w for w in p.warnings)
    with pytest.raises(re_.ReconcileConfigError, match="more than one record"):
        plan(tmp_path, b=b, duplicate_keys="error")


def test_text_amounts(tmp_path):
    s = pl.Series(["1,250.50", "$40", "(100)", "25-", " ", "abc", None])
    v, bad = re_.parse_amount_series(s)
    assert v.to_list() == [1250.5, 40.0, -100.0, -25.0, None, None, None] and bad == 1
    a = pl.DataFrame({"k": ["x", "y"], "v": ["1,000.00", "(50)"]})
    b = pl.DataFrame({"k": ["x", "y"], "v": [1000.0, -50.0]})
    p = plan(tmp_path, a, b, keys_a=["k"], keys_b=["k"], amounts_a=["v"], amounts_b=["v"])
    assert p.counts["matched"] == 2 and p.fully_reconciled
    assert any("Everything reconciles" in w for w in p.warnings)
    a2 = pl.DataFrame({"k": ["x"], "v": ["oops"]})
    p = plan(tmp_path, a2, b.head(1), keys_a=["k"], keys_b=["k"], amounts_a=["v"], amounts_b=["v"])
    assert any("could not be read" in w for w in p.warnings) and p.counts["differences"] == 1


def test_multiple_keys_and_amounts(tmp_path):
    a = pl.DataFrame({"inv": [1, 1, 2], "line": ["a", "b", "a"], "net": [10.0, 20.0, 30.0], "tax": [1.0, 2.0, 3.0]})
    b = pl.DataFrame({"I": [1, 1, 2], "L": ["a", "b", "a"], "N": [10.0, 20.0, 30.0], "T": [1.0, 2.5, 3.0]})
    p = plan(tmp_path, a, b, keys_a=["inv", "line"], keys_b=["I", "L"], amounts_a=["net", "tax"], amounts_b=["N", "T"])
    assert p.counts["matched"] == 2 and p._data.tables["Differences"]["Differs In"].to_list() == ["tax / T"]
    assert p._data.tables["Matched"].columns[:2] == ["inv", "line"]
    assert len(p.totals) == 2


def test_validation(tmp_path):
    for kw, msg in [({"keys_a": []}, "key column"), ({"keys_b": ["x", "y"]}, "key column"),
                    ({"amounts_a": []}, "amount column"), ({"duplicate_keys": "zz"}, "sum or error"),
                    ({"tolerance": -1}, "negative"), ({"keys_b": ["nope"]}, "not found"),
                    ({"amounts_a": ["nope"]}, "not found")]:
        with pytest.raises(re_.ReconcileConfigError, match=msg):
            plan(tmp_path, **kw)
    with pytest.raises(re_.ReconcileConfigError, match="output folder"):
        re_.plan_reconcile(wb(tmp_path, "a.xlsx", LEDGER), wb(tmp_path, "b.xlsx", BANK),
                           re_.ReconcileOptions(keys_a=["ref"], keys_b=["Reference"], amounts_a=["amount"],
                                                amounts_b=["Amt"]))


def test_execute_report_untouched_sources(tmp_path):
    pa, pb = wb(tmp_path, "a.xlsx", LEDGER), wb(tmp_path, "b.xlsx", BANK)
    before = (pa.read_bytes(), pb.read_bytes())
    p = re_.plan_reconcile(pa, pb, opts(tmp_path))
    assert not (tmp_path / "out").exists()
    res = re_.execute_reconcile(JobContext(), p)
    out = res.output_files[0]
    assert [s.name for s in rd.list_sheets(out)] == ["Summary", "Matched", "Differences", "Only in A", "Only in B"]
    assert rd.read_table(out, "Only in A").height == 2 and rd.read_table(out, "Differences").height == 1
    items = dict(zip(*rd.read_table(out, "Summary").to_dict(as_series=False).values()))
    assert items["Matched keys"] == "2" and items["amount / Amt: total A"] == "1,500.00"
    assert (pa.read_bytes(), pb.read_bytes()) == before


def test_released_changed_conflict_cancel(tmp_path):
    pa, pb = wb(tmp_path, "a.xlsx", LEDGER), wb(tmp_path, "b.xlsx", BANK)
    p = re_.plan_reconcile(pa, pb, opts(tmp_path))
    p.release()
    assert rd.read_table(re_.execute_reconcile(JobContext(), p).output_files[0], "Matched").height == 2
    p = re_.plan_reconcile(pa, pb, opts(tmp_path))
    p.release()
    wr.write_workbook({"S": LEDGER.head(2)}, pa, policy="overwrite")
    with pytest.raises(re_.ReconcileError, match="changed"):
        re_.execute_reconcile(JobContext(), p)
    out = tmp_path / "out"
    (out / "reconciliation_a_vs_b.xlsx").write_bytes(b"x")
    p = re_.plan_reconcile(pa, pb, opts(tmp_path, overwrite="error"))
    assert p.conflict and not p.can_run
    with pytest.raises(FileExistsError):
        re_.execute_reconcile(JobContext(), p)
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        re_.plan_reconcile(pa, pb, opts(tmp_path), ctx)


def test_roundtrip_and_large(tmp_path):
    o = opts(tmp_path, tolerance_pct=1.5)
    assert re_.ReconcileOptions.from_dict(o.to_dict()) == o
    n = 100_000
    a = pl.DataFrame({"k": list(range(n)), "v": [float(i) for i in range(n)]})
    b = pl.DataFrame({"k": list(range(10, n + 10)), "v": [float(i) for i in range(10, n + 10)]})
    d = re_.reconcile_frames(a, b, re_.ReconcileOptions(keys_a=["k"], keys_b=["k"], amounts_a=["v"], amounts_b=["v"]))
    assert d.counts["matched"] == n - 10 and d.counts["only_a"] == 10 and d.counts["only_b"] == 10
