import json

import pytest

from core import template_io as tio
from services.template_service import TemplateService
from tests.test_part_i_views import win  # noqa: F401


@pytest.fixture
def svc(ctx):
    return ctx.templates


def seed(svc):
    svc.save("data_cleaning", "Monthly", {"trim": True}, "clean it")
    svc.save("sort_data", "By date", {"keys": []})
    svc.save("mapping", "Branch layout", {"targets": []})
    svc.save("workflow", "Flow A", {"steps": []})


# --------------------------------------------------------------------------- service
def test_list_all_filter_and_search(svc):
    seed(svc)
    assert len(svc.list_all()) == 4
    assert [t.kind for t in svc.list_all()] == sorted(t.kind for t in svc.list_all())
    assert [t.name for t in svc.list_all("mapping")] == ["Branch layout"]
    assert [t.name for t in svc.list_all(search="CLEAN")] == ["Monthly"]          # description
    assert [t.name for t in svc.list_all(search="workflow")] == ["Flow A"]         # kind
    assert svc.list_all(search="zzz") == []


def test_rename_describe_duplicate_delete_across_table_kinds(svc):
    seed(svc)
    for kind, name in [("data_cleaning", "Monthly"), ("mapping", "Branch layout")]:     # operation table + dedicated table
        svc.rename(kind, name, "New name")
        assert svc.get(kind, name, mark_used=False) is None and svc.get(kind, "New name", mark_used=False)
        svc.set_description(kind, "New name", "  hello  ")
        assert svc.get(kind, "New name", mark_used=False).description == "hello"
        assert svc.duplicate(kind, "New name") == "New name (copy)"
        assert svc.duplicate(kind, "New name") == "New name (copy) (2)"
        assert len(svc.list(kind)) == 3
        svc.delete(kind, "New name (copy)")
        assert len(svc.list(kind)) == 2
    assert svc.get("data_cleaning", "New name (copy) (2)", mark_used=False).config == {"trim": True}


def test_rename_errors(svc):
    seed(svc)
    svc.save("data_cleaning", "Other", {})
    with pytest.raises(ValueError, match="already exists"):
        svc.rename("data_cleaning", "Monthly", "Other")
    with pytest.raises(ValueError, match="no longer exists"):
        svc.rename("data_cleaning", "Missing", "X")
    with pytest.raises(ValueError, match="needs a name"):
        svc.rename("data_cleaning", "Monthly", "  ")
    svc.rename("data_cleaning", "Monthly", "Monthly")                                   # same name: no-op
    svc.save("sort_data", "Monthly", {})                                                # same name in another kind is fine
    svc.rename("data_cleaning", "Monthly", "Other 2")
    with pytest.raises(ValueError):
        svc.set_description("sort_data", "Nope", "x")
    with pytest.raises(ValueError):
        svc.duplicate("sort_data", "Nope")


def test_import_policies(svc):
    seed(svc)
    mine = svc.get("data_cleaning", "Monthly", mark_used=False)
    items = [tio.TemplateItem("data_cleaning", "Monthly", "theirs", {"trim": False}),
             tio.TemplateItem("data_cleaning", "Brand new", "", {"a": 1})]
    assert svc.import_items(items, "skip") == {"added": 1, "replaced": 0, "renamed": 0, "skipped": 1}
    assert svc.get("data_cleaning", "Monthly", mark_used=False).config == mine.config
    svc.delete("data_cleaning", "Brand new")
    assert svc.import_items(items, "rename") == {"added": 1, "replaced": 0, "renamed": 1, "skipped": 0}
    assert svc.get("data_cleaning", "Monthly (2)", mark_used=False).config == {"trim": False}
    assert svc.import_items(items, "overwrite") == {"added": 0, "replaced": 2, "renamed": 0, "skipped": 0}
    assert svc.get("data_cleaning", "Monthly", mark_used=False).config == {"trim": False}
    with pytest.raises(ValueError, match="Choose skip"):
        svc.import_items(items, "x")


# --------------------------------------------------------------------------- file format
def test_export_import_round_trip_and_atomic(svc, tmp_path):
    seed(svc)
    path = tmp_path / "sub" / "t.json"
    assert tio.write_file(path, svc.list_all()) == 4
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format"] == "excelworks-templates" and len(data["templates"]) == 4
    assert not list(path.parent.glob(".tpl_*"))                                       # no temp file left behind
    parsed = tio.read_file(path)
    assert not parsed.skipped and {(i.kind, i.name) for i in parsed.items} == {(t.kind, t.name) for t in svc.list_all()}
    with pytest.raises(tio.TemplateFileError, match="nothing to export"):
        tio.write_file(path, [])


def test_read_file_rejects_bad_files(tmp_path):
    def write(obj, name="x.json"):
        p = tmp_path / name
        p.write_text(obj if isinstance(obj, str) else json.dumps(obj), encoding="utf-8")
        return p
    for content, msg in [("{broken", "not a valid template file"), ([1, 2], "not an ExcelWorks template"),
                         ({"format": "other"}, "not an ExcelWorks template"),
                         ({"format": tio.FORMAT, "version": 99, "templates": []}, "newer version"),
                         ({"format": tio.FORMAT, "version": 1}, "no templates"),
                         ({"format": tio.FORMAT, "version": 1, "templates": []}, "empty")]:
        with pytest.raises(tio.TemplateFileError, match=msg):
            tio.read_file(write(content))
    with pytest.raises(tio.TemplateFileError, match="could not be opened"):
        tio.read_file(tmp_path / "missing.json")
    big = write("x")
    big.write_bytes(b" " * (tio.MAX_BYTES + 1))
    with pytest.raises(tio.TemplateFileError, match="too large"):
        tio.read_file(big)
    many = write({"format": tio.FORMAT, "version": 1, "templates": [{}] * (tio.MAX_TEMPLATES + 1)})
    with pytest.raises(tio.TemplateFileError, match="more than"):
        tio.read_file(many)


def test_read_file_skips_invalid_entries_with_reasons(tmp_path):
    p = tmp_path / "m.json"
    p.write_text(json.dumps({"format": tio.FORMAT, "version": 1, "templates": [
        {"kind": "sort_data", "name": "Good", "config": {"a": 1}},
        {"kind": "Bad Kind!", "name": "BadKind", "config": {}},
        {"kind": "sort_data", "name": " ", "config": {}},
        {"kind": "sort_data", "name": "x" * 200, "config": {}},
        {"kind": "sort_data", "name": "NoConfig", "config": [1]},
        {"kind": "sort_data", "name": "BadDesc", "description": 5, "config": {}},
        "junk"]}), encoding="utf-8")
    parsed = tio.read_file(p)
    assert [i.name for i in parsed.items] == ["Good"] and len(parsed.skipped) == 6
    assert any("BadKind: it has no valid type" in s for s in parsed.skipped)


# --------------------------------------------------------------------------- view
def test_view_registered_with_help(win):
    from app.help_content import HELP
    win.navigate("template_mgmt")
    assert "template_mgmt" in HELP and "template_mgmt" in win._views


def test_view_lists_filters_and_edits(win, tmp_path):
    seed(win.ctx.templates)
    win.navigate("template_mgmt")
    v = win._views["template_mgmt"]
    assert v.table.visible_count() == 4 and "4 of 4" in v.count.text()
    assert v.kind_filter.count() == 5 and not v.btns["rename"].isEnabled()
    v.kind_filter.setCurrentIndex(v.kind_filter.findData("data_cleaning"))
    assert v.table.visible_count() == 1
    v.table.selectRow(0)
    assert v.selected().name == "Monthly" and '"trim": true' in v.detail.toPlainText()
    assert v.btns["rename"].isEnabled() and v.btns["open"].isEnabled()
    assert v.do_rename("data_cleaning", "Monthly", "Quarterly")
    assert v.table.visible_count() == 1 and v.table.record_model.row_at(0)["name"] == "Quarterly"
    assert not v.do_rename("data_cleaning", "Quarterly", " ")
    assert v.do_describe("data_cleaning", "Quarterly", "desc")
    v.search.setText("nothing like this")
    assert v.table.visible_count() == 0 and not v.btns["export_all"].isEnabled() and v.detail.toPlainText() == ""
    v.search.setText("")
    v.kind_filter.setCurrentIndex(0)
    assert v.table.visible_count() == 4
    v.do_delete("sort_data", "By date")
    assert v.table.visible_count() == 3 and v.kind_filter.findData("sort_data") == -1


def test_view_export_and_import(win, tmp_path):
    seed(win.ctx.templates)
    win.navigate("template_mgmt")
    v = win._views["template_mgmt"]
    out = tmp_path / "e.json"
    assert v.do_export(list(v._records.values()), str(out))
    assert not v.do_export([], str(out))
    assert v.do_import(str(out), "skip") == {"added": 0, "replaced": 0, "renamed": 0, "skipped": 4, "invalid": 0}
    counts = v.do_import(str(out), "rename")
    assert counts["renamed"] == 4 and v.table.visible_count() == 8
    bad = tmp_path / "bad.json"
    bad.write_text("nope")
    assert v.do_import(str(bad)) is None


def test_batch_settings_saved_from_operation_appear_and_open(win, qapp, tmp_path):
    import polars as pl
    from tests.test_part_i_views import load
    v = load(win, qapp, tmp_path, "data_cleaning", df=pl.DataFrame({"a": [" x "]}), name="s.xlsx")
    v.save_settings("Saved from screen")
    win.navigate("template_mgmt")
    t = win._views["template_mgmt"]
    t.search.setText("Saved from")
    t.table.selectRow(0)
    assert t.selected().kind == "data_cleaning" and t.table.record_model.row_at(0)["type"] == "Data Cleaning"
    t.open_clicked()
    assert win._current_id == "data_cleaning"
