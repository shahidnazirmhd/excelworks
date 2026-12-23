from app.constants import all_items
from ui.components.file_drop import filter_supported
from ui.main_window import MainWindow
from ui.theme import apply_theme, current_theme
from ui.views.registry import IMPLEMENTED


def test_every_nav_item_has_a_view_and_window_navigates(qapp, ctx):
    apply_theme(qapp, "light")
    win = MainWindow(ctx)
    win.show()
    for _cat, item in all_items():
        win.navigate(item.id)
        assert win.title.text() == item.label
    assert set(IMPLEMENTED) <= {i.id for _, i in all_items()}
    win.close()


def test_theme_toggle_persists(qapp, ctx):
    apply_theme(qapp, "light")
    win = MainWindow(ctx)
    win.toggle_theme()
    assert current_theme() == "dark" and ctx.settings.get("theme") == "dark"
    win.toggle_theme()
    assert current_theme() == "light"
    win.close()


def test_sidebar_search_filters(qapp, ctx):
    win = MainWindow(ctx)
    win.sidebar.search.setText("reconcil")
    visible = [i for i, it in win.sidebar._items.items() if not it.isHidden()]
    assert visible == ["reconciliation"]
    win.sidebar.search.setText("")
    assert all(not it.isHidden() for it in win.sidebar._items.values())
    win.close()


def test_favorite_toggle_and_register_files(qapp, ctx, tmp_path):
    win = MainWindow(ctx)
    win.navigate("split_excel")
    win._toggle_favorite()
    assert ctx.history.is_favorite("operation", "split_excel")
    f = tmp_path / "a.csv"
    f.write_text("x\n1\n")
    win.register_files([str(f)])
    assert ctx.history.recent_files()[0].path == str(f)
    win.navigate("overview")
    win.navigate("recent_files")
    win.close()


def test_filter_supported_files(tmp_path):
    (tmp_path / "ok.xlsx").write_text("x")
    (tmp_path / "~$lock.xlsx").write_text("x")
    (tmp_path / "bad.exe").write_text("x")
    good, bad = filter_supported([str(tmp_path / "ok.xlsx"), str(tmp_path / "~$lock.xlsx"),
                                  str(tmp_path / "bad.exe"), str(tmp_path / "ok.xlsx")])
    assert good == [str(tmp_path / "ok.xlsx")] and len(bad) == 2
