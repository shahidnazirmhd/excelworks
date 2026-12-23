import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from tests.test_part_i_views import load, run_to_end, wait_for, win  # noqa: F401


def test_registered_with_help(win):
    from app.help_content import HELP
    for vid in ("data_validation", "master_data", "standardization"):
        win.navigate(vid)
        assert vid in HELP and vid in win._views


def test_validation_view_flow(win, qapp, tmp_path):
    df = pl.DataFrame({"id": ["1", "2", "2"], "age": ["30", "200", "40"]})
    v = load(win, qapp, tmp_path, "data_validation", df=df)
    r = v.rows[0]
    r.column.setCurrentText("age")
    r.check.setCurrentIndex(r.check.findData("range"))
    r.v1.setText("0")
    r.v2.setText("120")
    v.add_row("id", "unique")
    rules = v.make_options().rules
    assert [x.check for x in rules] == ["range", "unique"] and rules[0].value2 == "120"
    out = run_to_end(v, qapp)
    assert out["Validation"].to_list()[0] == "OK" and "between 0 and 120" in out["Validation"][1] and "not unique" in out["Validation"][1]
    assert [s.name for s in rd.list_sheets(v.result.path)] == ["Data", "Issues", "Rule summary"]
    v._remove_row(v.rows[1])
    assert len(v.rows) == 1


def test_validation_view_bad_settings_stay(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path, "data_validation")
    r = v.rows[0]
    r.check.setCurrentIndex(r.check.findData("range"))     # no min or max typed
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp)
    assert v.page == 1 and v.plan is None


def test_master_view_flow(win, qapp, tmp_path):
    main = pl.DataFrame({"cust": ["Acme", "Globex", "Initech"], "n": [1, 2, 3]})
    mp = tmp_path / "master.xlsx"
    wr.write_workbook({"Data": pl.DataFrame({"name": ["ACME", "Globex"]})}, mp, policy="overwrite")
    v = load(win, qapp, tmp_path, "master_data", df=main, name="main.xlsx")
    with pytest.raises(ValueError):
        v.make_options()
    v.master_box.set_file(str(mp))
    assert wait_for(lambda: v.master_box.columns == ["name"], qapp)
    r = v.rows[0]
    r.main.setCurrentText("cust")
    r.master.setCurrentText("name")
    v.unused.setChecked(False)
    out = run_to_end(v, qapp)
    assert out["cust check"].to_list() == ["OK", "OK", "Not in master list"]
    assert [s.name for s in rd.list_sheets(v.result.path)] == ["Data", "Not in master"]
    assert rd.read_table(mp, "Data").height == 2


def test_standard_view_flow(win, qapp, tmp_path):
    df = pl.DataFrame({"country": ["UAE", "U.A.E.", "UK"], "mail": [" A@B.COM", "x@y.org", "q@z.com"]})
    v = load(win, qapp, tmp_path, "standardization", df=df)
    r = v.rows[0]
    r.kind.setCurrentIndex(r.kind.findData("mapping"))
    r.column.setCurrentText("country")
    r.mapping.setPlainText("UAE; U.A.E. = AE")
    r2 = v.add_row("email", "mail")
    steps = v.make_options().steps
    assert [s.kind for s in steps] == ["mapping", "email"] and steps[0].mapping.startswith("UAE")
    out = run_to_end(v, qapp)
    assert out["country"].to_list() == ["AE", "AE", "UK"] and out["mail"][0] == "a@b.com"
    assert [s.name for s in rd.list_sheets(v.result.path)] == ["Data", "Changes"]
    v._remove_row(r2)
    assert len(v.rows) == 1


def test_standard_view_bad_mapping_stays(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path, "standardization")
    r = v.rows[0]
    r.kind.setCurrentIndex(r.kind.findData("mapping"))
    r.mapping.setPlainText("no equals sign")
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp)
    assert v.page == 1 and v.plan is None
