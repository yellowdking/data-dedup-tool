"""Headless PySide6 tests for v2.2.0 Zero-Flash Startup, Native DWM Guard & Instant Theme Layer."""

from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QToolTip, QWidget

from src.core.config import ConfigManager
from src.ui import icons, theme as theme_mod, win32_style
from src.ui.app_context import AppContext
from src.ui.main_window import MainWindow
from src.ui.proxy_style import (
    ThemePopupStyler,
    build_qpalette,
    get_theme_popup_styler,
    sync_app_palette_and_popups,
)
from src.ui.theme import build_stylesheet, get_palette, set_active_appearance
from src.ui.widgets import ScrollableDetailDialog


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-v22-perf", "-platform", "offscreen"])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture(autouse=True)
def _reset_appearance(qapp: QApplication):
    set_active_appearance("linear", "comfortable")
    qapp.setStyleSheet("")
    yield
    set_active_appearance("linear", "comfortable")
    qapp.setStyleSheet("")
    sync_app_palette_and_popups(qapp, "light", preset="linear", density="comfortable")


def test_build_qpalette_dark_light_roles() -> None:
    pal_dark = build_qpalette("dark", preset="linear")
    pal_light = build_qpalette("light", preset="linear")

    assert pal_dark.color(QPalette.ColorRole.Window).name().lower() == "#111216"
    assert pal_dark.color(QPalette.ColorRole.Base).name().lower() == "#0e0f12"
    assert pal_dark.color(QPalette.ColorRole.ToolTipBase).name().lower() == "#16181d"
    assert pal_dark.color(QPalette.ColorRole.WindowText).name().lower() == "#f4f4f5"

    assert pal_light.color(QPalette.ColorRole.Window).name().lower() == "#fafafa"
    assert pal_light.color(QPalette.ColorRole.Base).name().lower() == "#ffffff"
    assert pal_light.color(QPalette.ColorRole.WindowText).name().lower() == "#09090b"

    # Fluent preset maps distinct accent/window colors cleanly
    pal_fluent = build_qpalette("dark", preset="fluent")
    assert pal_fluent.color(QPalette.ColorRole.Window).name().lower() == "#202124"
    assert pal_fluent.color(QPalette.ColorRole.Highlight).name().lower() == "#3b82f6"

    # All required palette roles are populated
    for role in (
        QPalette.ColorRole.Window,
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Base,
        QPalette.ColorRole.AlternateBase,
        QPalette.ColorRole.ToolTipBase,
        QPalette.ColorRole.ToolTipText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.Button,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.Highlight,
        QPalette.ColorRole.HighlightedText,
        QPalette.ColorRole.PlaceholderText,
    ):
        assert pal_dark.color(role).isValid()
        assert pal_light.color(role).isValid()


def test_theme_popup_styler_and_sync_palette_with_empty_app_qss(qapp: QApplication) -> None:
    qapp.setStyleSheet("")
    styler = sync_app_palette_and_popups(
        qapp, "dark", preset="linear", density="comfortable"
    )
    assert isinstance(styler, ThemePopupStyler)
    assert get_theme_popup_styler(qapp) is styler
    assert qapp.styleSheet() == ""
    assert qapp.palette().color(QPalette.ColorRole.Window).name().lower() == "#111216"
    assert QToolTip.palette().color(QPalette.ColorRole.ToolTipBase).name().lower() == "#16181d"

    dlg = ScrollableDetailDialog(title="提示", summary="测试", detail_text="内容")
    menu = QMenu()
    menu.addAction("操作一")
    try:
        dlg.show()
        menu.ensurePolished()
        _ = menu.sizeHint()
        QApplication.processEvents()

        assert dlg.property("_styled_appearance_key") == "dark|linear|comfortable"
        assert "#111216" in dlg.styleSheet()
        assert menu.property("_styled_appearance_key") == "dark|linear|comfortable"
        assert "#16181D" in menu.styleSheet() or "#16181d" in menu.styleSheet().lower()

        # Live switch updates visible dialogs without touching qapp.styleSheet()
        sync_app_palette_and_popups(qapp, "light", preset="linear", density="compact")
        QApplication.processEvents()
        assert qapp.styleSheet() == ""
        assert dlg.property("_styled_appearance_key") == "light|linear|compact"
        assert "#FAFAFA" in dlg.styleSheet() or "#fafafa" in dlg.styleSheet().lower()

        # Re-showing menu picks up the new appearance key lazily
        menu.show()
        QApplication.processEvents()
        assert menu.property("_styled_appearance_key") == "light|linear|compact"
        assert "#FFFFFF" in menu.styleSheet() or "#ffffff" in menu.styleSheet().lower()
    finally:
        menu.close()
        menu.deleteLater()
        dlg.close()
        dlg.deleteLater()
        QApplication.processEvents()


def test_build_stylesheet_lru_cache_and_appearance_keys() -> None:
    theme_mod._build_stylesheet_cached.cache_clear()

    qss_light_1 = build_stylesheet("light")
    qss_light_2 = build_stylesheet("light")
    assert qss_light_1 == qss_light_2
    info1 = theme_mod._build_stylesheet_cached.cache_info()
    assert info1.misses == 1 and info1.hits >= 1

    set_active_appearance("fluent", "compact")
    qss_fluent_compact = build_stylesheet("light")
    assert qss_fluent_compact != qss_light_1
    assert "padding: 2px 8px" in qss_fluent_compact

    set_active_appearance("linear", "comfortable")
    qss_light_3 = build_stylesheet("light")
    assert qss_light_3 == qss_light_1
    assert theme_mod._build_stylesheet_cached.cache_info().hits >= 2


def test_prewarm_common_icons_populates_light_and_dark_cache(qapp: QApplication) -> None:
    icons.clear_icon_cache()
    warmed = icons.prewarm_common_icons()
    assert warmed > 0
    cache_len_after_warm = len(icons._ICON_CACHE)
    brand_len_after_warm = len(icons._BRAND_CACHE)
    assert cache_len_after_warm > 0
    assert brand_len_after_warm >= 2

    for t in ("light", "dark"):
        p = get_palette(t)
        pm = icons.get_brand_pixmap(size=26, theme=t, dpr=2.0)
        assert not pm.isNull()
        ico_nav = icons.get_icon("database", 16, theme=t, active_color=p["icon_active"], dpr=2.0)
        ico_tb = icons.get_icon("search", 15, p["icon_muted"], theme=t, dpr=2.0)
        assert not ico_nav.isNull() and not ico_tb.isNull()

    # Cache hit: no new entries had to be rendered for prewarmed sidebar/toolbar icons
    assert len(icons._ICON_CACHE) == cache_len_after_warm
    assert len(icons._BRAND_CACHE) == brand_len_after_warm


def test_win32_dwm_tracking_guard_offscreen_and_mocked_win10(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert win32_style.is_windows_native_platform() is False

    w = QWidget()
    try:
        w.setAttribute(Qt.WidgetAttribute.WA_WState_Created, True)
        assert win32_style.apply_win32_window_theme(w, "dark") is False

        nudge_calls: list[tuple[int, int]] = []
        dwm_calls: list[tuple[int, int, int]] = []

        class _MockDwmapi:
            def DwmSetWindowAttribute(self, hwnd, attr, ptr, size):
                dwm_calls.append((int(hwnd), int(attr), int(ptr._obj.value)))
                return 0

        class _MockUser32:
            def IsWindow(self, hwnd):
                return True

            def SetWindowPos(self, hwnd, _after, _x, _y, _cx, _cy, flags):
                nudge_calls.append((int(hwnd), int(flags)))
                return True

        monkeypatch.setattr(win32_style, "is_windows_native_platform", lambda: True)
        monkeypatch.setattr(win32_style, "_load_win32_dlls", lambda: (_MockDwmapi(), _MockUser32()))
        monkeypatch.setattr(win32_style, "_get_windows_build", lambda: 18363)

        styler = win32_style.install_win32_window_styler(qapp, "dark")
        # Pre-map WinIdChange applies DWM dark mode while hidden without SWP_FRAMECHANGED
        QApplication.sendEvent(w, QEvent(QEvent.Type.WinIdChange))
        w_hwnd = int(w.winId())
        assert w.property("_win32_dwm_theme") == "dark"
        assert len(dwm_calls) >= 1
        assert [c for c in nudge_calls if c[0] == w_hwnd] == []

        # Initial Show with matching _win32_dwm_theme skips redundant Win10 SetWindowPos
        w.show()
        QApplication.processEvents()
        assert [c for c in nudge_calls if c[0] == w_hwnd] == []

        # Live theme switch while visible fires SWP_FRAMECHANGED and updates property
        styler.set_theme("light")
        assert w.property("_win32_dwm_theme") == "light"
        w_nudges = [c for c in nudge_calls if c[0] == w_hwnd]
        assert len(w_nudges) == 1
        assert bool(w_nudges[0][1] & win32_style.SWP_FRAMECHANGED)
    finally:
        w.close()
        w.deleteLater()
        QApplication.processEvents()


def test_app_craft_configuration_and_sync_leaves_global_qss_empty(
    qapp: QApplication,
) -> None:
    from src import app as app_mod

    qapp.setStyleSheet("")
    set_active_appearance("fluent", "compact")
    app_mod._configure_app_craft(
        qapp, theme="dark", preset="fluent", density="compact"
    )
    assert qapp.styleSheet() == ""
    assert qapp.palette().color(QPalette.ColorRole.Window).name().lower() == "#202124"
    styler = get_theme_popup_styler(qapp)
    assert styler is not None and styler.appearance_key == "dark|fluent|compact"

    app_mod._sync_global_craft_theme("light")
    assert qapp.styleSheet() == ""
    assert qapp.palette().color(QPalette.ColorRole.Window).name().lower() == "#f3f3f3"
    assert styler.appearance_key == "light|fluent|compact"


def test_main_window_zero_flash_hidden_after_init_and_fast_theme_switch(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    cfg_mgr = ConfigManager(data_dir=tmp_path / "data")
    cfg_mgr.config.theme = "dark"
    cfg_mgr.config.window_geometry.maximized = True
    cfg_mgr.config.window_geometry.qt_geometry_b64 = ""
    cfg_mgr.save()

    ctx = AppContext(config_manager=cfg_mgr)
    win = MainWindow(ctx)
    try:
        # Must NEVER map/show prematurely inside __init__ even when maximized=True
        assert win.isVisible() is False
        assert bool(win.windowState() & Qt.WindowState.WindowMaximized) is True
        assert qapp.styleSheet() == ""

        # Warm one cycle then verify fast theme toggle (< 120ms in offscreen CI)
        ctx.set_theme("light")
        t0 = time.perf_counter()
        ctx.set_theme("dark")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 120.0, f"Theme switch took {elapsed_ms:.2f}ms (expected < 120ms)"
        assert qapp.styleSheet() == ""
    finally:
        win.close()
        win.shutdown()
        QApplication.processEvents()
