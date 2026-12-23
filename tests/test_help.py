from PySide6.QtWidgets import QPushButton

from app.constants import all_items
from app.help_content import HELP, search, topic_for, topics_by_group
from ui.components.card import PageHeader
from ui.main_window import MainWindow
from ui.views.registry import IMPLEMENTED
import pytest


@pytest.fixture
def win(qapp, ctx):
    w = MainWindow(ctx)
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


def test_every_implemented_screen_has_topic():
    missing = [i for i in IMPLEMENTED if i not in HELP]
    assert not missing


def test_topic_content_complete():
    for t in HELP.values():
        assert t.title and t.summary and t.group, t.id
        assert t.steps, t.id
        if t.group in ("Excel Operations", "Data Transformation"):
            assert t.example, t.id
        for r in t.related:
            assert r in HELP, (t.id, r)
        assert "<h2>" in t.to_html()


def test_topic_ids_are_nav_ids_or_general():
    nav = {i.id for _c, i in all_items()}
    general = {t.id for t in HELP.values() if t.group == "General"} - nav
    assert general == {"getting_started", "workflow", "safety", "templates", "faq"}
    assert all(t.id in nav or t.id in general for t in HELP.values())


def test_fallback_and_search():
    assert topic_for("an_unwritten_screen") == "getting_started"
    assert topic_for("split_excel") == "split_excel"
    assert any(t.id == "split_excel" for t in search("split"))
    assert search("zzzqqq") == []
    assert sum(len(ts) for _g, ts in topics_by_group()) == len(HELP)


def test_help_button_on_every_screen(win, qapp):
    for _cat, item in all_items():
        win.navigate(item.id)
        v = win._views[item.id]
        h = v.findChild(PageHeader)
        if item.id == "help":
            assert h.help_btn is None
        else:
            assert h is not None and h.help_btn is not None, item.id


def test_help_button_opens_matching_topic(win, qapp):
    win.navigate("sort_data")
    btn = win._views["sort_data"].findChild(PageHeader).help_btn
    btn.click()
    assert win._current_id == "help"
    assert win._views["help"].current_topic == "sort_data"
    assert "Sort Data" in win._views["help"].browser.toPlainText()


def test_placeholder_and_f1_context(win, monkeypatch):
    from ui.views import registry
    monkeypatch.delitem(registry.IMPLEMENTED, "about")                  # every screen is built now: fake an unbuilt one
    monkeypatch.delitem(HELP, "about", raising=False)
    win.navigate("about")
    win._views["about"].findChild(PageHeader).help_btn.click()
    assert win._views["help"].current_topic == "getting_started"
    win.navigate("compare_excel")
    win.open_help()
    assert win._views["help"].current_topic == "compare_excel"
    win.open_help()  # already on help -> general page, no crash
    assert win._views["help"].current_topic == "getting_started"


def test_help_search_filters_tree(win):
    win.open_help("split_excel")
    v = win._views["help"]
    v.search_box.setText("reconcil")
    titles = [v.tree.topLevelItem(i).child(j).text(0) for i in range(v.tree.topLevelItemCount())
              for j in range(v.tree.topLevelItem(i).childCount())]
    assert "Excel Reconciliation" in titles and "Split Excel" not in titles
