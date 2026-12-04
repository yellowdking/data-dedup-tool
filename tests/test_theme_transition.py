"""v2.5.0: zero-overlay atomic theme switch, app.py DWM regression, Zero-QSS views, native craft parity, helpers."""

from __future__ import annotations

import ast
import os
import time
from types import SimpleNamespace
from collections import Counter
from pathlib import Path
from typing import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPixmap, QStandardItemModel
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QPlainTextEdit,
    QProgressBar, QPushButton, QSpinBox, QTableView, QTabBar, QVBoxLayout, QWidget,
)

from src import app as app_mod
from src.core.config import ConfigManager
from src.ui import main_window as mw_mod, native_style, theme_transition, win32_style
from src.ui.app_context import AppContext
from src.ui.delegates import SlimScrollBar, apply_table_density, enhance_table_view, sync_widget_craft_theme
from src.ui.main_window import MainWindow
from src.ui.proxy_style import (
    _SCOPED_QSS_KEY_PROP, apply_scoped_view_stylesheet, install_app_style, sync_app_palette_and_popups, sync_app_style_theme,
)
from src.ui.tables_widgets import _ColorDot
from src.ui.theme import (
    build_popup_stylesheet, build_sidebar_stylesheet, build_statusbar_stylesheet, build_stylesheet,
    build_tabbar_stylesheet, build_view_stylesheet, get_palette, set_active_appearance,
)
from src.ui.theme_transition import ThemeTransitionController
from src.ui.view_compare import CompareView
from src.ui.view_import import ImportView
from src.ui.view_settings import SettingsView
from src.ui.view_tables import TablesView

_pe = QApplication.processEvents
_vq = lambda t, v, p="linear", d="comfortable": build_view_stylesheet(t, v, preset=p, density=d)
_tq = lambda t, k: build_tabbar_stylesheet(t, k, preset="linear", density="comfortable")
_SRC_TT = Path(theme_transition.__file__).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-v25-theme", "-platform", "offscreen"])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture(autouse=True)
def _reset_appearance(qapp: QApplication):
    install_app_style(qapp, "light")
    for i in range(2):
        set_active_appearance("linear", "comfortable")
        qapp.setStyleSheet("")
        sync_app_palette_and_popups(qapp, "light", preset="linear", density="comfortable")
        sync_app_style_theme("light")
        if i == 0:
            yield
    if (st := getattr(qapp, win32_style._STYLER_ATTR, None)) is not None:
        qapp.removeEventFilter(st)
        delattr(qapp, win32_style._STYLER_ATTR)


def _wait_until(pred: Callable[[], bool], timeout_s: float = 2.5) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end and not pred():
        _pe()
        time.sleep(0.01)
    return pred()


def _make_ctx(tmp_path: Path, theme: str = "light", preset: str = "linear", density: str = "comfortable") -> AppContext:
    mgr = ConfigManager(data_dir=tmp_path / "app_data")
    mgr.config.theme, mgr.config.ui_preset, mgr.config.table_density = theme, preset, density
    mgr.save()
    return AppContext(config_manager=mgr)


def _open_win(tmp_path: Path, show: bool = True, **kw) -> MainWindow:
    win = MainWindow(_make_ctx(tmp_path, **kw))
    if show:
        win.resize(960, 620)
        win.show()
        _pe()
    return win


def _close_win(win: MainWindow) -> None:
    win.close()
    win.shutdown()
    _pe()


def _styled(w: QWidget) -> bool:
    return w is not None and (bool(w.styleSheet()) or _styled(w.parentWidget()))


def _close_views(ctx: AppContext, *views) -> None:
    for v in views:
        v.shutdown()
        v.close()
        v.deleteLater()
    ctx.close()
    _pe()


def _mock_win32(monkeypatch: pytest.MonkeyPatch, build: int, events: list[str] | None = None):
    dwm_calls, swp_calls = [], []

    class _Dwm:
        def DwmSetWindowAttribute(self, h, a, p, _s):
            dwm_calls.append((int(h), int(a), int(p._obj.value)))
            if events is not None:
                events.append(f"dwm:{int(h)}")
            return 0

    class _Usr:
        def IsWindow(self, _h):
            return True

        def SetWindowPos(self, h, *a):
            swp_calls.append((int(h), int(a[-1])))
            return True

    monkeypatch.setattr(win32_style, "is_windows_native_platform", lambda: True)
    monkeypatch.setattr(win32_style, "_load_win32_dlls", lambda: (_Dwm(), _Usr()))
    monkeypatch.setattr(win32_style, "_get_windows_build", lambda: build)
    return dwm_calls, swp_calls


def _set_platform(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setattr(theme_transition.QGuiApplication, "platformName", staticmethod(lambda: name))


def _rig(monkeypatch: pytest.MonkeyPatch, win: MainWindow, platform: str = "windows") -> list[str]:
    """Record apply / repaint / flush / dwm order of a live MainWindow."""
    events: list[str] = []
    _set_platform(monkeypatch, platform)
    orig_repaint, orig_sync = win.repaint, mw_mod.sync_win32_theme
    monkeypatch.setattr(win, "repaint", lambda *a, **k: (events.append("repaint"), orig_repaint(*a, **k))[1])
    monkeypatch.setattr(theme_transition, "flush_win32_gdi", lambda: (events.append("flush"), True)[1])
    monkeypatch.setattr(
        mw_mod, "sync_win32_theme",
        lambda theme, exclude_widget=None: (
            events.append(f"apply:{'on' if win.updatesEnabled() else 'off'}:{'excl' if exclude_widget is win else 'incl'}"),
            orig_sync(theme, exclude_widget=exclude_widget),
        )[1],
    )
    monkeypatch.setattr(
        mw_mod, "apply_win32_window_theme",
        lambda w, theme="light", **k: (events.append("dwm" if w is win else "dwm:other"), True)[1],
    )
    return events


# 1. Zero overlay invariant


def test_no_overlay_symbols_and_controller_never_running() -> None:
    for banned in ("_DissolveOverlay", "QRadialGradient", "QPixmap", ".grab(", "QTimer", "QPropertyAnimation"):
        assert banned not in _SRC_TT, banned
    for legacy in ("_DissolveOverlay", "ThemeTransitionOverlay", "_DISSOLVE_DURATION_MS", "_animations_enabled"):
        assert not hasattr(theme_transition, legacy), legacy
    ctrl = ThemeTransitionController()
    assert ctrl.is_running is False
    ctrl.cancel()
    ctrl.abort()
    ctrl.finish()
    assert ctrl.is_running is False
    host, events = QWidget(), []
    assert ctrl.run_transition(host, host, lambda: events.append("apply"), force_animate=True, duration_ms=500, veil_color="#000") is False
    assert events == ["apply"] and ctrl.is_running is False and host.updatesEnabled()


def test_zero_overlay_children_across_toggles_preset_and_density(qapp: QApplication, tmp_path: Path, monkeypatch) -> None:
    win = _open_win(tmp_path)
    try:
        for i in (*range(6), 0):
            win.switch_view(i)
        _pe()
        before = {id(w) for w in win._central.findChildren(QWidget)}
        ctrl, seen = win._theme_transition, []
        orig_impl = win._apply_theme_impl
        monkeypatch.setattr(
            win, "_apply_theme_impl",
            lambda *a, **k: (seen.append((ctrl.is_running, len(win._central.findChildren(QWidget)))), orig_impl(*a, **k))[1],
        )
        win._toggle_theme()
        win.ctx.set_ui_preset("fluent")
        win.ctx.set_table_density("compact")
        for _ in range(10):
            win._toggle_theme()
            assert ctrl.is_running is False and win.updatesEnabled()
        _pe()
        after = win._central.findChildren(QWidget)
        assert {id(w) for w in after} == before and len(after) == len(before)
        assert seen and all(not running and n == len(before) for running, n in seen)
        assert win.ctx.config.theme == "dark" and win._applied_appearance_key == ("dark", "fluent", "compact")
    finally:
        _close_win(win)


# 2. Atomic order: apply -> repaint -> flush -> dwm


def test_controller_run_transition_strict_order(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    host, ctrl, events = QWidget(), ThemeTransitionController(), []
    orig_repaint = host.repaint
    monkeypatch.setattr(host, "repaint", lambda *a, **k: (events.append("repaint"), orig_repaint(*a, **k))[1])
    monkeypatch.setattr(theme_transition, "flush_win32_gdi", lambda: (events.append("flush"), True)[1])
    apply_fn = lambda: events.append(f"apply:{'on' if host.updatesEnabled() else 'off'}")
    kw = dict(dwm_blend_fn=lambda t: events.append(f"dwm:{t}"), on_finished=lambda: events.append("done"))
    try:
        host.show()
        _pe()
        _set_platform(monkeypatch, "windows")
        assert ctrl.run_transition(host, host, apply_fn, **kw) is False
        assert events == ["apply:off", "repaint", "flush", "dwm:1.0", "done"] and host.updatesEnabled()

        _set_platform(monkeypatch, "offscreen")
        events.clear()
        assert ctrl.run_transition(host, host, apply_fn, **kw) is False
        assert events == ["apply:off", "dwm:1.0", "done"]

        _set_platform(monkeypatch, "windows")
        host.hide()
        events.clear()
        assert ctrl.run_transition(host, host, apply_fn, **kw) is False
        assert events == ["apply:off", "dwm:1.0", "done"] and not ctrl.is_running
    finally:
        _drop(host)


@pytest.mark.parametrize("action", ["toggle", "set_theme", "preset"])
def test_mainwindow_atomic_order_on_windows_platform(qapp: QApplication, tmp_path: Path, monkeypatch, action: str) -> None:
    win = _open_win(tmp_path)
    try:
        events = _rig(monkeypatch, win)
        {
            "toggle": win._toggle_theme,
            "set_theme": lambda: win.ctx.set_theme("dark", defer_save=True),
            "preset": lambda: win.ctx.set_ui_preset("fluent", defer_save=True),
        }[action]()
        assert events == ["apply:off:excl", "repaint", "flush", "dwm"]
        assert win.updatesEnabled() and not win._theme_transition.is_running
        events.clear()
        win._toggle_theme()
        win._toggle_theme()
        assert events == ["apply:off:excl", "repaint", "flush", "dwm"] * 2
    finally:
        _close_win(win)


def test_mainwindow_offscreen_or_hidden_skips_repaint_and_flush(qapp: QApplication, tmp_path: Path, monkeypatch) -> None:
    win = _open_win(tmp_path)
    try:
        events = _rig(monkeypatch, win, platform="offscreen")
        win._toggle_theme()
        assert events == ["apply:off:excl", "dwm"]
        _set_platform(monkeypatch, "windows")
        win.hide()
        events.clear()
        win._toggle_theme()
        assert events == ["apply:off:excl", "dwm"] and win._applied_appearance_key[0] == "light"
    finally:
        _close_win(win)


# 3. src/app.py premature DWM flip regression


def test_app_py_never_connects_global_craft_sync_to_theme_changed() -> None:
    src = Path(app_mod.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "theme_changed":
            pytest.fail("src/app.py must not touch ctx.theme_changed")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "connect":
            assert "_sync_global_craft_theme" not in ast.dump(node)


def test_smoke_boot_syncs_global_theme_once_and_ignores_runtime_toggles(qapp: QApplication, tmp_path: Path, monkeypatch) -> None:
    rec: list[str] = []
    seen: list[int] = []
    monkeypatch.setattr(app_mod, "_sync_global_craft_theme", lambda theme, exclude_widget=None: rec.append(theme))
    monkeypatch.setattr(app_mod, "_configure_crash_logging", lambda *a, **k: None)
    monkeypatch.setattr(app_mod, "_close_fault_log_handle", lambda: None)

    def _factory(ctx):
        w = MainWindow(ctx)
        ctx.set_theme("dark", defer_save=True)
        ctx.set_theme("light", defer_save=True)
        seen.append(len(rec))
        return w

    monkeypatch.setattr(app_mod, "MainWindow", _factory)
    assert app_mod._run_smoke_test(qapp, data_dir_arg=str(tmp_path / "smoke"), theme_arg="dark") == 0
    assert rec == ["dark"] and seen == [1]


def test_set_theme_never_flips_dwm_before_repaint_and_flush_on_mocked_win11(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    dwm_calls, _swp = _mock_win32(monkeypatch, 26300, events)
    win32_style.install_win32_window_styler(qapp, "light")  # same styler app.py installs
    dlg = QWidget()
    win = _open_win(tmp_path, show=False)
    try:
        dlg.show()
        win.resize(960, 620)
        win.show()
        _pe()
        hwnd, dlg_hwnd = int(win.winId()), int(dlg.winId())
        assert any(f"dwm:{hwnd}" == e for e in events)
        _set_platform(monkeypatch, "windows")
        orig_repaint = win.repaint
        monkeypatch.setattr(win, "repaint", lambda *a, **k: (events.append("repaint"), orig_repaint(*a, **k))[1])
        monkeypatch.setattr(theme_transition, "flush_win32_gdi", lambda: (events.append("flush"), True)[1])
        for theme, trigger in (
            ("dark", lambda: win.ctx.set_theme("dark", defer_save=True)),
            ("light", win._toggle_theme),
            ("dark", win._toggle_theme),
        ):
            events.clear()
            dwm_calls.clear()
            trigger()
            assert win.ctx.config.theme == theme
            mine = [i for i, e in enumerate(events) if e == f"dwm:{hwnd}"]
            assert mine and events.count("repaint") == 1 and events.count("flush") == 1
            assert events.index("repaint") < events.index("flush") < mine[0]
            assert any(i < events.index("repaint") for i, e in enumerate(events) if e == f"dwm:{dlg_hwnd}")
            caption = [v for h, a, v in dwm_calls if h == hwnd and a == win32_style.DWMWA_CAPTION_COLOR]
            assert caption[-1] == win32_style.hex_to_colorref(get_palette(theme)["win32_caption"])
    finally:
        _close_win(win)
        _drop(dlg)


# 4. 100% Zero-QSS MainWindow & 6 views


def _zero_qss_audit(win: MainWindow) -> int:
    assert win.styleSheet() == "" and win._sidebar.styleSheet() == "" and win._central.styleSheet() == ""
    assert win.statusBar().styleSheet() == "" and QApplication.instance().styleSheet() == ""
    dots = 0
    for idx in range(6):
        win.switch_view(idx)
        view = win._views[idx]
        assert view is not None and view.styleSheet() == "", (idx, type(view).__name__)
        for w in view.findChildren(QWidget):
            if w.isWindow():  # lazily themed popups / dialogs are the only allowed QSS carriers
                continue
            assert w.styleSheet() == "", (idx, type(w).__name__, w.objectName())
            dots += isinstance(w, (SlimScrollBar, _ColorDot)) or w.objectName() == "EmptyStateIconWell"
    tv = win._views[2]
    assert tv._dedup_result_tabs.tabBar().styleSheet() == "" and tv._dedup_result_tabs.objectName() == "DedupResultTabs"
    for w in win._sidebar.findChildren(QWidget):
        assert w.styleSheet() == "", (type(w).__name__, w.objectName())
    return dots


def test_mainwindow_and_six_views_are_zero_qss_across_every_appearance(qapp: QApplication, tmp_path: Path) -> None:
    win = _open_win(tmp_path)
    try:
        total = _zero_qss_audit(win)
        assert total > 0 and win.statusBar().isHidden()
        for theme, preset, density in (
            ("dark", "linear", "comfortable"), ("dark", "fluent", "comfortable"), ("light", "fluent", "compact"),
            ("dark", "fluent", "compact"), ("light", "linear", "compact"), ("light", "linear", "comfortable"),
        ):
            win.ctx.set_ui_preset(preset)
            win.ctx.set_table_density(density)
            win.ctx.set_theme(theme)
            assert win._applied_appearance_key == (theme, preset, density)
            _zero_qss_audit(win)
    finally:
        _close_win(win)


def test_live_round_trip_renders_deterministically(qapp: QApplication, tmp_path: Path) -> None:
    win = _open_win(tmp_path)
    try:
        light = win._central.grab().toImage()
        win._toggle_theme()
        _pe()
        dark = win._central.grab().toImage()
        assert light != dark
        win._toggle_theme()
        _pe()
        assert win._central.grab().toImage() == light
        win._toggle_theme()
        _pe()
        assert win._central.grab().toImage() == dark
    finally:
        _close_win(win)


# 5. Native craft parity (1.0x & 1.5x)


def _px(q: QColor) -> int:
    return 0xFF000000 | (q.red() << 16) | (q.green() << 8) | q.blue()


def _colors(w: QWidget, scale: float, bg: QColor) -> Counter:
    pm = QPixmap(round(w.width() * scale), round(w.height() * scale))
    pm.setDevicePixelRatio(scale)
    pm.fill(bg)
    w.render(pm)
    img = pm.toImage().convertToFormat(QImage.Format.Format_RGB32)
    return Counter(memoryview(bytes(img.constBits())).cast("I"))


def _craft_host() -> tuple[QWidget, dict[str, tuple[QWidget, str, str]]]:
    """name -> (widget, mode, token); ``fill`` = dominant colour, ``has`` = token painted."""
    host, lay = QWidget(), QVBoxLayout()
    host.setLayout(lay)
    B, V = QPushButton, "variant"
    spec = {
        "primary": (B, {V: "primary"}, "", "OK", "fill", "cb"), "danger": (B, {V: "danger"}, "", "Del", "fill", "d0"),
        "danger-outline": (B, {V: "danger-outline"}, "", "Del", "has", "db"), "outline": (B, {V: "outline"}, "", "Out", "has", "br"),
        "ghost": (B, {V: "ghost"}, "", "Ghost", "has", "ts"), "segment": (B, {"segment": 1}, "", "Seg", "has", "ts"),
        "filterPill": (B, {"filterPill": 1}, "", "Pill", "fill", "ba"), "metricPill": (B, {"metricPill": "warning"}, "", "Warn", "fill", "ws"),
        "nav": (B, {"nav": 1}, "", "Nav", "fill", "bx"), "workspace": (B, {}, "WorkspaceSwitcher", "WS", "fill", "bs"),
        "badge": (QLabel, {"badge": "success"}, "", "ok", "fill", "ss"), "navBadge": (QLabel, {"navBadge": "warning"}, "", "12", "fill", "ws"),
        "lineedit": (QLineEdit, {}, "", "", "fill", "bi"), "combo": (QComboBox, {}, "", "", "fill", "bi"),
        "spin": (QSpinBox, {}, "", "", "fill", "bi"), "plain": (QPlainTextEdit, {}, "", "", "fill", "bi"),
        "dropzone": (QFrame, {}, "DropZone", "", "fill", "bs"), "banner": (QFrame, {"coverageState": "full"}, "CoverageBanner", "", "fill", "bs"),
        "sidebar": (QFrame, {}, "Sidebar", "", "fill", "bb"), "tabbar": (QTabBar, {}, "", "", "has", "ac"),
        "header": (QHeaderView, {}, "", "", "fill", "ba"), "list": (QListWidget, {}, "", "", "fill", "bs"),
        "coverageBar": (QProgressBar, {"coverageLevel": "high"}, "CoverageBar", "", "has", "ac"),
    }
    out: dict[str, tuple[QWidget, str, str]] = {}
    for name, (cls, props, obj, text, mode, tok) in spec.items():
        w = QHeaderView(Qt.Orientation.Horizontal) if cls is QHeaderView else (cls(text) if text else cls())
        for k, v in props.items():
            w.setProperty(k, v)
        if obj:
            w.setObjectName(obj)
        if cls is QTabBar:
            w.addTab("One")
            w.addTab("Two")
        elif cls is QHeaderView:
            w.setModel(QStandardItemModel(1, 3, w))
            w.setFixedSize(160, 30)
        elif cls is QProgressBar:
            w.setValue(60)
            w.setTextVisible(False)
            w.setFixedSize(150, 8)
        else:
            w.setFixedSize(150, 60 if cls in (QPlainTextEdit, QListWidget) else 36)
        if props.get("nav"):
            w.setCheckable(True)
            w.setChecked(True)
        lay.addWidget(w)
        out[name] = (w, mode, tok)
    return host, out


def test_native_item_text_elides_each_line_separately(qapp: QApplication) -> None:
    lw = QListWidget()
    lw.addItem("采购清单A.xlsx\n40 行 × 4 列")
    lw.setFixedSize(170, 80)
    lw.show()
    _pe()
    img = lw.grab().toImage()
    assert any(img.pixelColor(x, y).lightness() < 140 for x in range(100, 150) for y in range(18, 30))
    _drop(lw)


@pytest.mark.parametrize("scale", [1.0, 1.5])
@pytest.mark.parametrize("preset", ["linear", "fluent"])
def test_zero_qss_native_controls_match_palette_tokens_and_switch_crisply(qapp: QApplication, preset: str, scale: float) -> None:
    dominant: dict[str, dict[str, int]] = {}
    for theme in ("light", "dark"):
        set_active_appearance(preset, "comfortable")
        sync_app_palette_and_popups(qapp, theme, preset=preset, density="comfortable")
        sync_app_style_theme(theme)
        cmap = native_style.get_qcolor_map(theme, preset)
        host, items = _craft_host()
        try:
            host.resize(220, 1400)
            host.show()
            _pe()
            assert not _styled(host) and all(not _styled(w) for w, _m, _t in items.values())
            for name, (w, mode, tok) in items.items():
                cnt = _colors(w, scale, host.palette().window().color())
                assert len(cnt) >= 2, f"{theme}/{name} blank"
                want = _px(cmap[tok])
                if mode == "fill":
                    assert cnt.most_common(1)[0][0] == want, f"{theme}/{preset}/{name}: dominant != {tok}"
                else:
                    assert want in cnt, f"{theme}/{preset}/{name}: {tok} not painted"
                dominant.setdefault(name, {})[theme] = cnt.most_common(1)[0][0]
        finally:
            _drop(host)
    for name, per in dominant.items():
        assert per["light"] != per["dark"], f"{name} identical in Light and Dark"


@pytest.mark.parametrize("scale", [1.0, 1.5])
@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("preset", ["linear", "fluent"])
@pytest.mark.parametrize("qss", [False, True])
def test_combobox_fusion_bevel_no_leak_pixels(qapp: QApplication, scale: float, theme: str, preset: str, qss: bool) -> None:
    set_active_appearance(preset, "comfortable")
    sync_app_palette_and_popups(qapp, theme, preset=preset, density="comfortable")
    install_app_style(qapp, theme)
    sync_app_style_theme(theme)

    host = QWidget()
    if qss:
        host.setStyleSheet(build_view_stylesheet(theme, "library", preset=preset, density="comfortable"))
    lay, card, strip = QVBoxLayout(host), QFrame(host), QFrame(host)
    card.setProperty("card", True)
    strip.setProperty("summaryStrip", True)
    combos: list[QComboBox] = []
    for parent, p_lay in ((host, lay), (card, QHBoxLayout(card)), (strip, QHBoxLayout(strip))):
        cb = QComboBox(parent)
        cb.addItems(["全部记录", "全部前缀"])
        cb.setFixedSize(140, 30)
        p_lay.addWidget(cb)
        combos.append(cb)
    lay.addWidget(card)
    lay.addWidget(strip)
    try:
        host.show()
        _pe()
        assert _styled(host) is qss
        for cb in combos:
            pm = QPixmap(int(round(cb.width() * scale)), int(round(cb.height() * scale)))
            pm.setDevicePixelRatio(scale)
            pm.fill(QColor(0, 0, 0, 0))
            cb.render(pm)
            img = pm.toImage()
            for y in range(int(2 * scale), img.height() - int(2 * scale)):
                for x in range(img.width() - int(4 * scale), img.width()):
                    c = img.pixelColor(x, y)
                    assert (c.red(), c.green(), c.blue()) not in ((85, 85, 85), (170, 170, 170))
    finally:
        _drop(host)


# 6. Backward-compatible helpers


def _shown_widgets(*ws: QWidget) -> None:
    for w in ws:
        w.setAttribute(Qt.WidgetAttribute.WA_WState_Created, True)
        w.show()
    _pe()


def _drop(*ws: QWidget) -> None:
    for w in ws:
        w.close()
        w.deleteLater()
    _pe()


def test_win32_blend_mocked_win11_lerp_snap_and_throttling(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    dwm_calls, swp_calls = _mock_win32(monkeypatch, 22621)
    w, W = QWidget(), win32_style
    try:
        _shown_widgets(w)
        hwnd = int(w.winId())
        pl, pd = get_palette("light", preset="linear"), get_palette("dark", preset="linear")
        blend = lambda t: (dwm_calls.clear(), W.blend_win32_window_theme(w, "light", "dark", t))[1]
        attrs = lambda: {a: v for h, a, v in dwm_calls if h == hwnd}

        assert blend(0.0)
        assert attrs()[W.DWMWA_USE_IMMERSIVE_DARK_MODE] == 0
        assert attrs()[W.DWMWA_CAPTION_COLOR] == W.hex_to_colorref(pl["win32_caption"])
        assert blend(0.25) and set(attrs()) == {W.DWMWA_CAPTION_COLOR, W.DWMWA_BORDER_COLOR}
        assert blend(0.25) and dwm_calls == []
        assert blend(0.5)
        assert attrs()[W.DWMWA_USE_IMMERSIVE_DARK_MODE] == 1
        assert attrs()[W.DWMWA_TEXT_COLOR] == W.hex_to_colorref(pd["text_primary"])
        assert blend(1.0) and w.property(W._DWM_THEME_PROP) == "dark" and swp_calls == []
        assert W.apply_win32_window_theme(w, "dark") and w.property(W._DWM_BLEND_CACHE_PROP) is None
    finally:
        _drop(w)


def test_win32_mocked_win10_single_swp_framechanged_and_exclude_widget(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    dwm_calls, swp_calls = _mock_win32(monkeypatch, 18363)
    w_main, w_dlg, W = QWidget(), QWidget(), win32_style
    try:
        _shown_widgets(w_main, w_dlg)
        W.apply_win32_window_theme(w_main, "light")
        mh, dh = int(w_main.winId()), int(w_dlg.winId())
        swp_calls.clear()
        for step in (0.0, 0.25, 0.49, 0.5, 0.75, 1.0):
            assert W.blend_win32_window_theme(w_main, "light", "dark", step)
        mswp = [c for c in swp_calls if c[0] == mh]
        assert len(mswp) == 1 and bool(mswp[0][1] & W.SWP_FRAMECHANGED)

        W.apply_win32_window_theme(w_main, "light")
        W.apply_win32_window_theme(w_dlg, "light")
        dwm_calls.clear()
        assert W.sync_win32_theme("dark", exclude_widget=w_main) >= 1
        assert w_dlg.property(W._DWM_THEME_PROP) == "dark" and w_main.property(W._DWM_THEME_PROP) == "light"
        assert any(h == dh for h, _a, _v in dwm_calls) and all(h != mh for h, _a, _v in dwm_calls)
    finally:
        _drop(w_dlg, w_main)


def test_flush_win32_gdi_guarded_and_calls_gdiflush_when_native(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    assert win32_style.flush_win32_gdi() is False
    calls: list[int] = []

    monkeypatch.setattr(win32_style, "is_windows_native_platform", lambda: True)
    monkeypatch.setattr(win32_style, "_load_gdi32_dll", lambda: SimpleNamespace(GdiFlush=lambda: calls.append(1) or 1))
    assert win32_style.flush_win32_gdi() is True and calls == [1]


def test_app_context_defer_save_debounce_and_close_flush(qapp: QApplication, tmp_path: Path) -> None:
    data_dir = tmp_path / "app_data"
    mgr = ConfigManager(data_dir=data_dir)
    saves, orig = [], mgr.save
    mgr.save = lambda: (saves.append(time.monotonic()), orig())[1]  # type: ignore[method-assign]
    ctx = AppContext(config_manager=mgr)
    try:
        saves.clear()
        ctx.set_theme("dark")
        ctx.set_ui_preset("fluent")
        ctx.set_table_density("compact")
        assert len(saves) == 3

        saves.clear()
        ctx.set_theme("light", defer_save=True)
        ctx.set_ui_preset("linear", defer_save=True)
        ctx.set_table_density("comfortable", defer_save=True)
        assert len(saves) == 0 and ctx._pending_config_save
        assert _wait_until(lambda: len(saves) >= 1) and len(saves) == 1 and not ctx._pending_config_save

        saves.clear()
        ctx.flush_deferred_config_save()
        assert len(saves) == 0

        ctx.set_theme("dark", defer_save=True)
        ctx.close()
        assert len(saves) == 1 and not ctx._pending_config_save
        assert ConfigManager(data_dir=data_dir).config.theme == "dark"
    finally:
        ctx.close()
        _pe()


def test_scoped_view_stylesheet_compare_and_settings(qapp: QApplication, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    cmp_v, set_v = CompareView(ctx), SettingsView(ctx)
    try:
        qss_d = _vq("dark", "compare")
        key_d = ("dark", "linear", "comfortable")
        apply_scoped_view_stylesheet(cmp_v, qss_d, key_d)
        ma, mb = cmp_v._mode_stack.widget(0), cmp_v._mode_stack.widget(1)
        assert cmp_v.styleSheet() == "" and cmp_v._header.styleSheet() == qss_d and _styled(cmp_v._db_input)
        assert mb.styleSheet() == "" and mb.property(_SCOPED_QSS_KEY_PROP) is None and not _styled(cmp_v._ab_input_a)

        cmp_v._mode_stack.setCurrentIndex(1)
        _pe()
        assert _styled(cmp_v._ab_input_a) and cmp_v._ab_empty_state.styleSheet() == qss_d

        qss_l = _vq("light", "compare", "fluent", "compact")
        apply_scoped_view_stylesheet(cmp_v, qss_l, ("light", "fluent", "compact"))
        assert cmp_v._header.styleSheet() == qss_l and cmp_v._ab_empty_state.styleSheet() == qss_l
        assert ma.styleSheet() == "" and cmp_v._db_empty_state.styleSheet() == qss_d
        cmp_v._mode_stack.setCurrentIndex(0)
        _pe()
        assert cmp_v._db_empty_state.styleSheet() == qss_l

        qss_s = _vq("dark", "settings")
        apply_scoped_view_stylesheet(set_v, qss_s, key_d)
        assert set_v.styleSheet() == "" and set_v._tabs.styleSheet() == ""
        assert set_v._tabs.tabBar().styleSheet() == _tq("dark", "normal")
        assert _styled(set_v._test_input)
        assert set_v._tabs.widget(1).styleSheet() == "" and not _styled(set_v._rules_table)
        assert set_v._tabs.widget(2).styleSheet() == "" and not _styled(set_v._db_path_label)
        for idx, leaf in ((1, set_v._rules_table), (2, set_v._db_path_label)):
            set_v._tabs.setCurrentIndex(idx)
            _pe()
            assert _styled(leaf)
        assert _styled(set_v._backup_empty)
    finally:
        _close_views(ctx, cmp_v, set_v)


def test_scoped_view_stylesheet_tables_and_import(qapp: QApplication, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    tbl_v, imp_v = TablesView(ctx), ImportView(ctx)
    try:
        key_d = ("dark", "linear", "comfortable")
        apply_scoped_view_stylesheet(tbl_v, _vq("dark", "tables"), key_d)
        wt = tbl_v._work_tabs
        assert tbl_v.styleSheet() == "" and wt.styleSheet() == ""
        assert wt.tabBar().styleSheet() == _tq("dark", "normal")
        assert _styled(tbl_v._preview_search)
        assert wt.widget(1).styleSheet() == "" and not _styled(tbl_v._dedup_search)
        assert wt.widget(2).styleSheet() == "" and not _styled(tbl_v._btn_run_merge)

        wt.setCurrentIndex(1)
        _pe()
        assert _styled(tbl_v._dedup_search)
        tbl_v._dedup_stack.setCurrentIndex(1)
        _pe()
        drt = tbl_v._dedup_result_tabs
        assert drt.tabBar().styleSheet() == _tq("dark", "dedup_compact")
        assert _styled(tbl_v._tv_dedup_cross)
        for sub, tv in ((1, tbl_v._tv_dedup_intra), (2, tbl_v._tv_dedup_inter), (3, tbl_v._tv_dedup_unique)):
            assert drt.widget(sub).styleSheet() == "" and not _styled(tv)
            drt.setCurrentIndex(sub)
            _pe()
            assert _styled(tv)

        wt.setCurrentIndex(2)
        _pe()
        assert _styled(tbl_v._btn_run_merge)

        apply_scoped_view_stylesheet(imp_v, _vq("dark", "import"), key_d)
        assert imp_v.styleSheet() == "" and _styled(imp_v._drop_zone) and not _styled(imp_v._table_new)

        imp_v.show()
        imp_v._workspace_widget.setVisible(True)
        _pe()
        it = imp_v._tabs
        assert it.tabBar().styleSheet() == _tq("dark", "subtabs")
        assert _styled(imp_v._table_new)
        for t_idx, leaf in ((1, imp_v._table_db_dup), (2, imp_v._table_batch_dup), (3, imp_v._table_unrec)):
            assert it.widget(t_idx).styleSheet() == "" and not _styled(leaf)
            it.setCurrentIndex(t_idx)
            _pe()
            assert _styled(leaf)
    finally:
        _close_views(ctx, tbl_v, imp_v)


def test_sliced_qss_builders_and_backward_compatible_full_stylesheet() -> None:
    sb = build_sidebar_stylesheet("dark", preset="fluent", density="compact")
    assert "QFrame#Sidebar" in sb and "WorkspaceSwitcher" in sb
    for excl in ("QTableView", "QMainWindow", "QStatusBar", "QMenu"):
        assert excl not in sb

    st = build_statusbar_stylesheet("light")
    assert "QStatusBar" in st and len(st) < 300

    menu_qss = build_popup_stylesheet("dark", "menu")
    assert "QMenu" in menu_qss and "QTableView" not in menu_qss
    assert "QDialog" in build_popup_stylesheet("light", "dialog", preset="fluent")

    assert "7px 14px" in build_tabbar_stylesheet("light", "normal")
    assert "5px 12px" in build_tabbar_stylesheet("light", "subtabs")
    assert "4px 5px" in build_tabbar_stylesheet("light", "dedup_compact")

    for vkey in ("library", "import", "tables", "compare", "duplicates", "settings", "all"):
        vq = _vq("light", vkey)
        assert "QLabel" in vq and "QFrame#Sidebar{" not in vq and "QMainWindow" not in vq and "QStatusBar" not in vq
    assert "QFrame#CoverageBanner" in build_view_stylesheet("dark", "compare")
    assert "QListWidget#TablesSourceList" in build_view_stylesheet("dark", "tables")

    full = build_stylesheet("dark", preset="linear", density="compact")
    for req in ("QMainWindow", "QFrame#Sidebar", "QTableView", "QStatusBar", "QMenu"):
        assert req in full


def test_density_noop_guard_on_modern_item_delegate(qapp: QApplication) -> None:
    host = QWidget()
    tv = QTableView(host)
    tv.setModel(QStandardItemModel(4, 2, tv))
    delegate = enhance_table_view(tv, theme="light")
    layouts, orig_l = [], tv.doItemsLayout
    tv.doItemsLayout = lambda: (layouts.append(1), orig_l())[1]  # type: ignore[method-assign]
    try:
        delegate.set_row_height(delegate._row_height)
        apply_table_density(host, "comfortable")
        sync_widget_craft_theme(host, "dark")
        assert layouts == [] and delegate.theme() == "dark"
        apply_table_density(host, "compact")
        assert len(layouts) == 1
    finally:
        _drop(host)
