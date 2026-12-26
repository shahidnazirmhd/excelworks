import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import lookup_engine as le
from core import partial_lookup_engine as pe
from core.job import JobContext
from tests.test_part_i_views import load, run_to_end, wait_for, win  # noqa: F401

DETAILS = ["Order Number 1245 by Ahmed", "Order Number 1246 by John", "Order 12450 by Mia", "Ref A91245 closed",
           "Orders 1245 and 1246 merged", "Invoice 1245B", None, "Note #1245, urgent"]
LK = pl.DataFrame({"Order Details": DETAILS, "Rep": ["Ahmed", "John", "Mia", "Zed", "Both", "Inv", "Blank", "Hash"]})


def join(main, lk=LK, **kw):
    o = pe.PartialLookupOptions(main_key="Key", search_column="Order Details", **kw)
    return pe.join_frames(main, lk, o, 2)


def test_issue_example_numeric_keys_join_the_text_rows():
    main = pl.DataFrame({"Key": [1245, 1246]})
    lk = pl.DataFrame({"Order Details": ["Order Number 1245 by Ahmed", "Order Number 1246 by John"]})
    res, stats, detail, notes = join(main, lk)
    assert res["Order Details"].to_list() == ["Order Number 1245 by Ahmed", "Order Number 1246 by John"]
    assert detail is None and not notes


def test_whole_key_only_never_inside_longer_numbers_or_words():
    res = join(pl.DataFrame({"Key": ["1245"]}), duplicates="all")[0]
    assert res["Rep"].to_list() == ["Ahmed", "Both", "Hash"]          # not 12450, A91245 or 1245B
    assert join(pl.DataFrame({"Key": ["245"]}))[0]["Rep"].to_list() == [None]
    assert join(pl.DataFrame({"Key": ["91245"]}))[0]["Rep"].to_list() == [None]   # only inside A91245: touches 'A'
    assert join(pl.DataFrame({"Key": ["12450"]}))[0]["Rep"].to_list() == ["Mia"]


def test_one_cell_with_several_keys_is_found_by_each():
    res = join(pl.DataFrame({"Key": ["1246"]}), duplicates="all")[0]
    assert res["Rep"].to_list() == ["John", "Both"]


def test_text_keys_case_and_trim():
    lk = pl.DataFrame({"Order Details": ["Shipped by ACME-Corp today", "acme corp ltd", "Acme Corporation"]})
    main = pl.DataFrame({"Key": ["  Acme  ", "acme corp", "ACME-CORP", "Acme Corp"]})
    res, *_ = join(main, lk, duplicates="all")
    # "acme" alone: whole word in rows 0 (ACME-Corp), 1 and 2
    assert res.filter(pl.col("Key") == "  Acme  ")["Order Details"].to_list() == [
        "Shipped by ACME-Corp today", "acme corp ltd", "Acme Corporation"]
    assert res.filter(pl.col("Key") == "acme corp")["Order Details"].to_list() == ["acme corp ltd"]   # key with a space
    assert res.filter(pl.col("Key") == "ACME-CORP")["Order Details"].to_list() == ["Shipped by ACME-Corp today"]
    strict = join(pl.DataFrame({"Key": ["acme"]}), lk, ignore_case=False, duplicates="all")[0]
    assert strict["Order Details"].to_list() == ["acme corp ltd"]


def test_number_formats_float_and_trailing_zero_keys_match():
    res = join(pl.DataFrame({"Key": [1245.0, 1246]}))[0]
    assert res["Rep"].to_list() == ["Ahmed", "John"]
    assert join(pl.DataFrame({"Key": ["1245.0"]}))[0]["Rep"].to_list() == ["Ahmed"]


def test_duplicate_policies_and_notes():
    main = pl.DataFrame({"Key": ["1245", "9999"], "id": [1, 2]})
    first, _, _, notes = join(main)
    assert first["Rep"].to_list() == ["Ahmed", None] and any("first row" in n for n in notes)
    assert join(main, duplicates="last")[0]["Rep"].to_list() == ["Hash", None]
    allr, stats, _, notes = join(main, duplicates="all")
    assert allr["Rep"].to_list() == ["Ahmed", "Both", "Hash", None]
    assert {s["item"]: s["value"] for s in stats}["Keys found in more than one lookup row"] == "1"
    with pytest.raises(pe.PartialLookupConfigError, match="more than one lookup row"):
        join(main, duplicates="error")


def test_unmatched_main_rows_and_lookup_rows_are_listed():
    main = pl.DataFrame({"Key": ["1245", "777", None]})
    res, stats, detail, notes = join(main, join_type="left", status_column=True)
    vals = {s["item"]: s["value"] for s in stats}
    assert vals["Main rows found in the lookup text"] == "1" and vals["Main rows not found"] == "2"
    assert res["Lookup status"].to_list() == ["Found", "Not found", "Not found"]
    main_nf = detail.filter(pl.col("List") == "Main row not found")
    assert main_nf["Row"].to_list() == [3, 4]
    lk_nf = detail.filter(pl.col("List") == "Lookup row with no main key")
    assert 4 in lk_nf["Row"].to_list() and "Order 12450 by Mia" in lk_nf["Value"].to_list()
    assert 8 not in lk_nf["Row"].to_list()                                    # the empty lookup cell is not listed
    assert any("2 main row" in n for n in notes)


def test_inner_and_anti_join_types():
    main = pl.DataFrame({"Key": ["1245", "777", "1246"], "n": [1, 2, 3]})
    inner = join(main, join_type="inner")[0]
    assert inner["n"].to_list() == [1, 3] and inner["Rep"].to_list() == ["Ahmed", "John"]
    anti = join(main, join_type="anti")[0]
    assert anti.columns == ["Key", "n"] and anti["n"].to_list() == [2]


def test_main_order_is_kept_and_brought_columns_get_unique_names():
    main = pl.DataFrame({"Key": ["1246", "1245"], "Rep": ["x", "y"]})
    res = join(main, bring=["Rep", "Order Details"])[0]
    assert res.columns == ["Key", "Rep", "Rep (lookup)", "Order Details"]
    assert res["Key"].to_list() == ["1246", "1245"] and res["Rep (lookup)"].to_list() == ["John", "Ahmed"]


def test_minimum_key_length_skips_short_keys():
    main = pl.DataFrame({"Key": ["1", "1245"]})
    lk = pl.DataFrame({"Order Details": ["Order 1 of 3", "Order 1245"]})
    assert join(main, lk)[0]["Order Details"].to_list() == ["Order 1 of 3", "Order 1245"]
    res, _, _, notes = join(main, lk, min_key_length=2)
    assert res["Order Details"].to_list() == [None, "Order 1245"] and any("shorter than 2" in n for n in notes)


def test_keys_with_punctuation_use_the_boundary_check():
    lk = pl.DataFrame({"Order Details": ["Ticket AB-123 open", "Ticket AB-1234 open", "XAB-123 old", "see AB-123."]})
    res = join(pl.DataFrame({"Key": ["AB-123"]}), lk, duplicates="all")[0]
    assert res["Order Details"].to_list() == ["Ticket AB-123 open", "see AB-123."]


def test_option_validation_and_missing_columns():
    base = dict(lookup_file="f", main_key="Key", search_column="Order Details")
    for kw, msg in [(dict(lookup_file=""), "lookup file"), (dict(main_key=""), "main key"),
                    (dict(search_column=""), "search in"), (dict(join_type="x"), "join type"),
                    (dict(duplicates="x"), "Duplicates"), (dict(min_key_length=0), "minimum key length"),
                    (dict(suffix=" "), "suffix")]:
        with pytest.raises(pe.PartialLookupConfigError, match=msg):
            pe.validate_options(pe.PartialLookupOptions(**{**base, **kw}))
    with pytest.raises(pe.PartialLookupConfigError, match="Lookup table"):
        join(pl.DataFrame({"Key": ["1"]}), lk=pl.DataFrame({"Other": ["a"]}))
    with pytest.raises(pe.t.TableOpConfigError):
        join(pl.DataFrame({"Nope": ["1"]}))


def test_run_on_real_files_writes_a_new_file_and_leaves_inputs_alone(tmp_path):
    main, lk = tmp_path / "main.xlsx", tmp_path / "orders.xlsx"
    wr.write_workbook({"Data": pl.DataFrame({"Key": [1245, 1246, 777], "Amount": [10, 20, 30]})}, main, policy="overwrite")
    wr.write_workbook({"Data": LK}, lk, policy="overwrite")
    before = (main.read_bytes(), lk.read_bytes())
    o = pe.PartialLookupOptions(main_key="Key", search_column="Order Details", lookup_file=str(lk), duplicates="first",
                                bring=["Rep"], status_column=True, output_dir=str(tmp_path / "out"))
    res = pe.run_partial_lookup(JobContext(), main, o)
    out = rd.read_table(res.output_files[0])
    assert out.columns == ["Key", "Amount", "Rep", "Lookup status"]
    assert out["Rep"].to_list() == ["Ahmed", "John", None] and out["Lookup status"].to_list() == ["Found", "Found", "Not found"]
    assert (main.read_bytes(), lk.read_bytes()) == before and res.records == 3
    plan = pe.plan_partial_lookup(main, o)
    try:
        assert plan.stats and plan.detail is not None
    finally:
        plan.release()


def test_existing_exact_match_lookup_is_unchanged():
    main = pl.DataFrame({"id": ["1245", "1246"]})
    lk = pl.DataFrame({"code": ["Order 1245 by Ahmed", "1246"], "city": ["Paris", "Rome"]})
    o = le.LookupOptions(keys=[le.KeyPair("id", "code")])
    res = le.join_frames(main, lk, o, 2)[0]
    assert res["city"].to_list() == [None, "Rome"]            # exact match only: the long text is not found


def test_screen_flow(win, qapp, tmp_path):  # noqa: F811
    main = pl.DataFrame({"Key": ["1245", "1246", "777"], "Amount": [1, 2, 3]})
    lp = tmp_path / "orders.xlsx"
    wr.write_workbook({"Data": LK}, lp, policy="overwrite")
    v = load(win, qapp, tmp_path, "partial_lookup", df=main, name="main.xlsx")
    with pytest.raises(ValueError):
        v.make_options()                                      # no lookup file yet
    v.set_lookup(str(lp))
    assert wait_for(lambda: v.lookup_columns == ["Order Details", "Rep"], qapp)
    assert v.main_key.currentText() == "Key" and v.main_key.count() == 2
    v.search_col.setCurrentText("Order Details")
    o = v.make_options()
    assert (o.main_key, o.search_column, o.join_type, o.duplicates) == ("Key", "Order Details", "left", "first")
    v.bring.set_checked(["Rep"])
    v.status.setChecked(True)
    out = run_to_end(v, qapp)
    assert out["Rep"].to_list() == ["Ahmed", "John", None] and out["Lookup status"].to_list() == ["Found", "Found", "Not found"]
    assert v.plan.detail is not None and "Main row not found" in v.plan.detail["List"].to_list()
    assert rd.read_table(lp, "Data").columns == ["Order Details", "Rep"]       # the lookup file is untouched


def test_screen_is_listed_and_the_old_lookup_screen_still_exists(win):
    from app.constants import find_item
    assert find_item("partial_lookup")[1].label == "Partial Key Lookup and Join"
    assert find_item("lookup_join")[1].label == "Lookup and Join"
    win.navigate("lookup_join")
    win.navigate("partial_lookup")
    assert win._views["lookup_join"].__class__.__name__ == "LookupView"
    assert win._views["partial_lookup"].__class__.__name__ == "PartialLookupView"
