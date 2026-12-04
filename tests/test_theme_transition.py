"""Tests for v2.4.1 88ms lockstep OutQuad dissolve, synchronous central QPalette,
scoped QSS, sliced QSS builders, QComboBox Fusion bevel fix, and Win32 DWM blend.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPalette, QPixmap, QStandardItemModel
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QTableView, QVBoxLayout, QWidget,
)

from src.core.config import ConfigManager
from src.ui import theme_transition, win32_style
from src.ui.app_context import AppContext
from src.ui.delegates import apply_table_density, enhance_table_view, sync_widget_craft_theme
from src.ui.main_window import MainWindow
from src.ui.proxy_style import (
    _SCOPED_QSS_KEY_PROP, apply_scoped_view_stylesheet, install_app_style, sync_app_palette_and_popups,
)
from src.ui.theme import (
    build_popup_stylesheet, build_sidebar_stylesheet, build_statusbar_stylesheet,
    build_stylesheet, build_tabbar_stylesheet, build_view_stylesheet, get_palette, set_active_appearance,
)
from src.ui.theme_transition import (
    _DISSOLVE_DURATION_MS, ThemeTransitionController, ThemeTransitionOverlay, _DissolveOverlay,
)
from src.ui.view_compare import CompareView
from src.ui.view_import import ImportView
from src.ui.view_settings import SettingsView
from src.ui.view_tables import TablesView

_pe = QApplication.processEvents


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-v24-theme", "-platform", "offscreen"])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture(autouse=True)
def _reset_appearance(qapp: QApplication):
    install_app_style(qapp, "light")
    for _ in range(2):
        set_active_appearance("linear", "comfortable")
        qapp.setStyleSheet("")
        sync_app_palette_and_popups(qapp, "light", preset="linear", density="comfortable")
        if _ == 0:
            yield
    if hasattr(qapp, win32_style._STYLER_ATTR):
        if (st := getattr(qapp, win32_style._STYLER_ATTR, None)) is not None:
            qapp.removeEventFilter(st)
        delattr(qapp, win32_style._STYLER_ATTR)


def _wait_until(pred: Callable[[], bool], timeout_s: float = 2.5) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        _pe()
        if pred():
            _pe()
            return True
        time.sleep(0.01)
    _pe()
    return bool(pred())


def _make_ctx(tmp_path: Path, theme: str = "light") -> AppContext:
    mgr = ConfigManager(data_dir=tmp_path / "app_data")
    mgr.config.theme, mgr.config.ui_preset, mgr.config.table_density = theme, "linear", "comfortable"
    mgr.save()
    return AppContext(config_manager=mgr)


def _argb(pm: QPixmap) -> QImage:
    img = pm.toImage()
    if img.format() != QImage.Format.Format_ARGB32_Premultiplied:
        img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(1.0)
    return img


def _mismatch(a: QImage, b: QImage) -> int:
    if a.size() != b.size():
        return max(1, a.width() * a.height())
    if a == b:
        return 0
    ba, bb = bytes(a.constBits()), bytes(b.constBits())
    return sum(1 for i in range(0, min(len(ba), len(bb)), 4) if ba[i : i + 4] != bb[i : i + 4])


def _l1(a: QImage, b: QImage, stride: int = 16) -> int:
    return sum(abs(x - y) for x, y in zip(memoryview(a.constBits())[:: stride * 4], memoryview(b.constBits())[:: stride * 4]))


def _styled(w: QWidget) -> bool:
    cur: QWidget | None = w
    while cur is not None:
        if cur.styleSheet():
            return True
        cur = cur.parentWidget()
    return False


def _close_views(ctx: AppContext, *views) -> None:
    for v in views:
        v.shutdown()
        v.close()
        v.deleteLater()
    ctx.close()
    _pe()


def _sample_host(w: int, h: int) -> tuple[QWidget, Callable[[str], None]]:
    host = QWidget()
    host.resize(w, h)
    lay = QVBoxLayout(host)
    lay.setContentsMargins(64, 64, 64, 64)
    card = QFrame()
    card.setFrameShape(QFrame.Shape.StyledPanel)
    cl = QHBoxLayout(card)
    cl.addWidget(QLabel("Sample"))
    cl.addStretch(1)
    cl.addWidget(QPushButton("Switch"))
    lay.addWidget(card)
    lay.addStretch(1)

    def _apply(theme: str) -> None:
        host.setStyleSheet(
            "QWidget{background:#101216;color:#F4F4F5;}QFrame{background:#181A20;border:1px solid #2A2D37;}QPushButton{background:#5E6AD2;color:#FFF;padding:6px 12px;}"
            if theme == "dark"
            else "QWidget{background:#FAFAFA;color:#09090B;}QFrame{background:#FFFFFF;border:1px solid #E4E4E7;}QPushButton{background:#18181B;color:#FFF;padding:6px 12px;}"
        )

    _apply("light")
    return host, _apply


# 1. 88ms OutQuad Single-Snapshot Dissolve & Zero Radial Variance


@pytest.mark.parametrize("size", [(960, 620), (1281, 801)])
def test_dissolve_single_snapshot_monotonic_and_zero_radial_variance(qapp: QApplication, size: tuple[int, int]) -> None:
    assert _DISSOLVE_DURATION_MS == 88 and ThemeTransitionOverlay is _DissolveOverlay
    assert "QRadialGradient" not in Path(theme_transition.__file__).read_text(encoding="utf-8")

    w, h = size
    host, apply_fn = _sample_host(w, h)
    ctrl = ThemeTransitionController(host)
    try:
        host.show()
        _pe()
        old_img = _argb(host.grab())

        grabs: list[int] = []
        orig_grab = host.grab
        host.grab = lambda *a, **kw: (grabs.append(1), orig_grab(*a, **kw))[1]  # type: ignore[method-assign]
        started = ctrl.run_transition(host, host, lambda: apply_fn("dark"), force_animate=True)
        host.grab = orig_grab  # type: ignore[method-assign]

        ov = ctrl._overlay
        assert started and len(grabs) == 1 and ctrl.is_running and ov is not None
        assert isinstance(ov._old_pm, QPixmap) and not ov._old_pm.isNull()
        for legacy in ("_old_img", "_new_img", "_scratch"):
            assert not hasattr(ov, legacy) and not hasattr(ctrl, legacy)

        if ctrl._timer is not None:
            ctrl._timer.stop()
        ov.hide()
        new_img = _argb(host.grab())
        ov.show()
        ov.raise_()
        assert _l1(old_img, new_img) > 0

        steps = (0.0, 0.25, 0.5, 0.75, 1.0)
        d_old, d_new, frames = [], [], {}
        for p in steps:
            assert ctrl.render_frame_at(p) == pytest.approx(1.0 - (1.0 - p) ** 2, abs=1e-6)
            _pe()
            fr = _argb(host.grab())
            frames[p] = fr
            d_old.append(_l1(fr, old_img))
            d_new.append(_l1(fr, new_img))

        assert d_old[0] == 0 and d_new[-1] == 0
        for i in range(len(steps) - 1):
            assert d_old[i] < d_old[i + 1] and d_new[i] > d_new[i + 1]
        assert _mismatch(frames[0.0], old_img) == 0 and _mismatch(frames[1.0], new_img) == 0

        # Zero radial spatial variance at progress=0.5 (OutQuad=0.75, opacity=0.25)
        dpr = max(1.0, host.devicePixelRatioF())
        tr = frames[0.5].pixelColor(int((w - 16) * dpr), int(16 * dpr))
        bl = frames[0.5].pixelColor(int(16 * dpr), int((h - 16) * dpr))
        old_bg = old_img.pixelColor(int(16 * dpr), int((h - 16) * dpr))
        new_bg = new_img.pixelColor(int(16 * dpr), int((h - 16) * dpr))
        for ch in ("red", "green", "blue"):
            assert abs(getattr(tr, ch)() - getattr(bl, ch)()) <= 2
            exp = 0.25 * getattr(old_bg, ch)() + 0.75 * getattr(new_bg, ch)()
            assert abs(getattr(tr, ch)() - exp) <= 2

        done: list[str] = []
        ctrl._on_finished = lambda: done.append("ok")
        ctrl.finish()
        assert done == ["ok"] and not ctrl.is_running and ctrl._overlay is None
    finally:
        ctrl.cancel()
        host.close()
        host.deleteLater()
        _pe()


@pytest.mark.parametrize("size", [(960, 620), (1281, 801)])
def test_mainwindow_force_animate_dissolve_and_finish(qapp: QApplication, tmp_path: Path, size: tuple[int, int]) -> None:
    ctx = _make_ctx(tmp_path)
    win = MainWindow(ctx)
    win._force_theme_animate = True
    assert not hasattr(win, "_pending_theme_anchor")
    try:
        win.resize(*size)
        win.show()
        _pe()

        win._toggle_theme()
        ctrl = win._theme_transition
        assert ctrl.is_running and ctrl._duration_ms == 88
        assert isinstance(ctrl._overlay, _DissolveOverlay)
        assert ctrl._overlay.isVisible() and ctrl._overlay.geometry() == win._central.rect()

        ctrl.render_frame_at(1.0)
        t1_img = _argb(win._central.grab())
        ctrl.finish()
        assert not ctrl.is_running and ctrl._overlay is None and win._central.findChildren(_DissolveOverlay) == []
        assert _mismatch(t1_img, _argb(win._central.grab())) == 0

        win.ctx.set_ui_preset("fluent")
        assert ctrl.is_running and ctrl._duration_ms == 88
        assert _wait_until(lambda: not ctrl.is_running)
        assert ctrl._overlay is None and win._central.findChildren(_DissolveOverlay) == []
        live_fluent = _argb(win._central.grab())
        win._apply_theme("dark", force=True)
        _pe()
        assert _mismatch(live_fluent, _argb(win._central.grab())) == 0
    finally:
        win.close()
        win.shutdown()
        _pe()


# 2. Rapid 6x Mid-Flight Toggle Reversals


def test_rapid_six_mid_flight_toggle_reversals(qapp: QApplication, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    win = MainWindow(ctx)
    win._force_theme_animate = True
    try:
        win.resize(960, 620)
        win.show()
        _pe()
        init_img = _argb(win._central.grab())

        win._toggle_theme()
        first_ov = win._theme_transition._overlay
        assert win._theme_transition.is_running and first_ov is not None
        win._theme_transition.render_frame_at(0.4)
        _pe()

        win._toggle_theme()
        rev_ov = win._theme_transition._overlay
        assert win._theme_transition.is_running and rev_ov is not None and rev_ov is not first_ov
        assert not rev_ov._old_pm.isNull() and _mismatch(_argb(rev_ov._old_pm), init_img) > 0

        for _ in range(6):
            win._toggle_theme()
            _pe()

        assert _wait_until(lambda: not win._theme_transition.is_running)
        _pe()
        assert not win._theme_transition.is_running and win._theme_transition._overlay is None
        assert win._central.findChildren(_DissolveOverlay) == []
        assert win._applied_appearance_key is not None and win._applied_appearance_key[0] == win.ctx.config.theme

        final_img = _argb(win._central.grab())
        win._apply_theme(win.ctx.config.theme, force=True)
        _pe()
        assert _mismatch(final_img, _argb(win._central.grab())) == 0
    finally:
        win.close()
        win.shutdown()
        _pe()


# 3 & 4. Immediate abort()/cancel() & Offscreen/Hidden Default Bypass


def test_mainwindow_abort_on_resize_hide_and_shutdown(qapp: QApplication, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    win = MainWindow(ctx)
    win._force_theme_animate = True
    try:
        win.resize(960, 620)
        win.show()
        _pe()
        for act in (lambda: win.resize(1040, 680), win.hide, win.shutdown):
            if not win.isVisible():
                win.show()
                _pe()
            win._toggle_theme()
            assert win._theme_transition.is_running
            act()
            _pe()
            assert not win._theme_transition.is_running and win._theme_transition._overlay is None
    finally:
        win.close()
        win.shutdown()
        _pe()


def test_offscreen_and_hidden_default_bypass(qapp: QApplication, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    win = MainWindow(ctx)
    try:
        win._force_theme_animate = True
        assert not win.isVisible()
        win.ctx.set_theme("dark")
        assert not win._theme_transition.is_running and win._applied_appearance_key == ("dark", "linear", "comfortable")

        win._force_theme_animate = False
        win.resize(960, 620)
        win.show()
        _pe()
        win._toggle_theme()
        assert not win._theme_transition.is_running and win._applied_appearance_key == ("light", "linear", "comfortable")

        ctrl, zero_w, events = ThemeTransitionController(), QWidget(), []
        zero_w.resize(0, 0)
        assert not ctrl.run_transition(
            win, zero_w, lambda: events.append("apply"),
            dwm_blend_fn=lambda t: events.append(f"dwm:{t}"),
            on_finished=lambda: events.append("done"), force_animate=True,
        )
        assert events == ["apply", "dwm:1.0", "done"] and not ctrl.is_running
        zero_w.deleteLater()
    finally:
        win.close()
        win.shutdown()
        _pe()


# 5. Mocked Win11 & Win10 blend_win32_window_theme + sync_win32_theme


def _mock_win32(monkeypatch: pytest.MonkeyPatch, build: int):
    dwm_calls, swp_calls = [], []

    class _Dwm:
        def DwmSetWindowAttribute(self, h, a, p, _s):
            dwm_calls.append((int(h), int(a), int(p._obj.value)))
            return 0

    class _Usr:
        def IsWindow(self, _h):
            return True

        def SetWindowPos(self, h, _a, _x, _y, _cx, _cy, f):
            swp_calls.append((int(h), int(f)))
            return True

    monkeypatch.setattr(win32_style, "is_windows_native_platform", lambda: True)
    monkeypatch.setattr(win32_style, "_load_win32_dlls", lambda: (_Dwm(), _Usr()))
    monkeypatch.setattr(win32_style, "_get_windows_build", lambda: build)
    return dwm_calls, swp_calls


def test_win32_blend_mocked_win11_lerp_snap_and_throttling(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    dwm_calls, swp_calls = _mock_win32(monkeypatch, 22621)
    w = QWidget()
    try:
        w.setAttribute(Qt.WidgetAttribute.WA_WState_Created, True)
        w.show()
        _pe()
        hwnd = int(w.winId())
        pl, pd = get_palette("light", preset="linear"), get_palette("dark", preset="linear")

        dwm_calls.clear()
        assert win32_style.blend_win32_window_theme(w, "light", "dark", 0.0)
        a0 = {a: v for h, a, v in dwm_calls if h == hwnd}
        assert a0[win32_style.DWMWA_USE_IMMERSIVE_DARK_MODE] == 0
        assert a0[win32_style.DWMWA_CAPTION_COLOR] == win32_style.hex_to_colorref(pl["win32_caption"])

        dwm_calls.clear()
        assert win32_style.blend_win32_window_theme(w, "light", "dark", 0.25)
        assert {a for h, a, _ in dwm_calls if h == hwnd} == {win32_style.DWMWA_CAPTION_COLOR, win32_style.DWMWA_BORDER_COLOR}
        dwm_calls.clear()
        assert win32_style.blend_win32_window_theme(w, "light", "dark", 0.25) and dwm_calls == []

        dwm_calls.clear()
        assert win32_style.blend_win32_window_theme(w, "light", "dark", 0.5)
        a50 = {a: v for h, a, v in dwm_calls if h == hwnd}
        assert a50[win32_style.DWMWA_USE_IMMERSIVE_DARK_MODE] == 1
        assert a50[win32_style.DWMWA_TEXT_COLOR] == win32_style.hex_to_colorref(pd["text_primary"])

        assert win32_style.blend_win32_window_theme(w, "light", "dark", 1.0)
        assert w.property(win32_style._DWM_THEME_PROP) == "dark" and swp_calls == []
        assert win32_style.apply_win32_window_theme(w, "dark") and w.property(win32_style._DWM_BLEND_CACHE_PROP) is None
    finally:
        w.close()
        w.deleteLater()
        _pe()


def test_win32_blend_mocked_win10_single_swp_framechanged_and_exclude_widget(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch,
) -> None:
    dwm_calls, swp_calls = _mock_win32(monkeypatch, 18363)
    w_main, w_dlg = QWidget(), QWidget()
    try:
        for w in (w_main, w_dlg):
            w.setAttribute(Qt.WidgetAttribute.WA_WState_Created, True)
            w.show()
        _pe()
        win32_style.apply_win32_window_theme(w_main, "light")
        mh, dh = int(w_main.winId()), int(w_dlg.winId())

        dwm_calls.clear()
        swp_calls.clear()
        for step in (0.0, 0.25, 0.49, 0.5, 0.75, 1.0):
            assert win32_style.blend_win32_window_theme(w_main, "light", "dark", step)
        mswp = [c for c in swp_calls if c[0] == mh]
        assert len(mswp) == 1 and bool(mswp[0][1] & win32_style.SWP_FRAMECHANGED)

        win32_style.apply_win32_window_theme(w_main, "light")
        win32_style.apply_win32_window_theme(w_dlg, "light")
        dwm_calls.clear()
        assert win32_style.sync_win32_theme("dark", exclude_widget=w_main) >= 1
        assert w_dlg.property(win32_style._DWM_THEME_PROP) == "dark" and w_main.property(win32_style._DWM_THEME_PROP) == "light"
        assert any(h == dh for h, _a, _v in dwm_calls) and all(h != mh for h, _a, _v in dwm_calls)
    finally:
        for w in (w_dlg, w_main):
            w.close()
            w.deleteLater()
        _pe()


# 6. AppContext defer_save=True 300ms Debounce Coalescing & close() Flush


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


# 7. apply_scoped_view_stylesheet across Compare / Tables / Settings / Import


def test_scoped_view_stylesheet_compare_and_settings(qapp: QApplication, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    cmp_v, set_v = CompareView(ctx), SettingsView(ctx)
    try:
        qss_d = build_view_stylesheet("dark", "compare", preset="linear", density="comfortable")
        key_d = ("dark", "linear", "comfortable")
        apply_scoped_view_stylesheet(cmp_v, qss_d, key_d)
        ma, mb = cmp_v._mode_stack.widget(0), cmp_v._mode_stack.widget(1)
        assert cmp_v.styleSheet() == "" and cmp_v._header.styleSheet() == qss_d and _styled(cmp_v._db_input)
        assert mb.styleSheet() == "" and mb.property(_SCOPED_QSS_KEY_PROP) is None and not _styled(cmp_v._ab_input_a)

        cmp_v._mode_stack.setCurrentIndex(1)
        _pe()
        assert _styled(cmp_v._ab_input_a) and cmp_v._ab_empty_state.styleSheet() == qss_d

        qss_l = build_view_stylesheet("light", "compare", preset="fluent", density="compact")
        apply_scoped_view_stylesheet(cmp_v, qss_l, ("light", "fluent", "compact"))
        assert cmp_v._header.styleSheet() == qss_l and cmp_v._ab_empty_state.styleSheet() == qss_l
        assert ma.styleSheet() == "" and cmp_v._db_empty_state.styleSheet() == qss_d
        cmp_v._mode_stack.setCurrentIndex(0)
        _pe()
        assert cmp_v._db_empty_state.styleSheet() == qss_l

        qss_s = build_view_stylesheet("dark", "settings", preset="linear", density="comfortable")
        apply_scoped_view_stylesheet(set_v, qss_s, key_d)
        assert set_v.styleSheet() == "" and set_v._tabs.styleSheet() == ""
        assert set_v._tabs.tabBar().styleSheet() == build_tabbar_stylesheet("dark", "normal", preset="linear", density="comfortable")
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
        apply_scoped_view_stylesheet(tbl_v, build_view_stylesheet("dark", "tables", preset="linear", density="comfortable"), key_d)
        wt = tbl_v._work_tabs
        assert tbl_v.styleSheet() == "" and wt.styleSheet() == ""
        assert wt.tabBar().styleSheet() == build_tabbar_stylesheet("dark", "normal", preset="linear", density="comfortable")
        assert _styled(tbl_v._preview_search)
        assert wt.widget(1).styleSheet() == "" and not _styled(tbl_v._dedup_search)
        assert wt.widget(2).styleSheet() == "" and not _styled(tbl_v._btn_run_merge)

        wt.setCurrentIndex(1)
        _pe()
        assert _styled(tbl_v._dedup_search)
        tbl_v._dedup_stack.setCurrentIndex(1)
        _pe()
        drt = tbl_v._dedup_result_tabs
        assert drt.tabBar().styleSheet() == build_tabbar_stylesheet("dark", "dedup_compact", preset="linear", density="comfortable")
        assert _styled(tbl_v._tv_dedup_cross)
        for sub, tv in ((1, tbl_v._tv_dedup_intra), (2, tbl_v._tv_dedup_inter), (3, tbl_v._tv_dedup_unique)):
            assert drt.widget(sub).styleSheet() == "" and not _styled(tv)
            drt.setCurrentIndex(sub)
            _pe()
            assert _styled(tv)

        wt.setCurrentIndex(2)
        _pe()
        assert _styled(tbl_v._btn_run_merge)

        apply_scoped_view_stylesheet(imp_v, build_view_stylesheet("dark", "import", preset="linear", density="comfortable"), key_d)
        assert imp_v.styleSheet() == "" and _styled(imp_v._drop_zone) and not _styled(imp_v._table_new)

        imp_v.show()
        imp_v._workspace_widget.setVisible(True)
        _pe()
        it = imp_v._tabs
        assert it.tabBar().styleSheet() == build_tabbar_stylesheet("dark", "subtabs", preset="linear", density="comfortable")
        assert _styled(imp_v._table_new)
        for t_idx, leaf in ((1, imp_v._table_db_dup), (2, imp_v._table_batch_dup), (3, imp_v._table_unrec)):
            assert it.widget(t_idx).styleSheet() == "" and not _styled(leaf)
            it.setCurrentIndex(t_idx)
            _pe()
            assert _styled(leaf)
    finally:
        _close_views(ctx, tbl_v, imp_v)


# 8. QComboBox Fusion Bevel Regression at 1.0x & 1.5x DPI


@pytest.mark.parametrize("scale", [1.0, 1.5])
@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("preset", ["linear", "fluent"])
def test_combobox_fusion_bevel_no_leak_pixels(qapp: QApplication, scale: float, theme: str, preset: str) -> None:
    set_active_appearance(preset, "comfortable")
    sync_app_palette_and_popups(qapp, theme, preset=preset, density="comfortable")
    install_app_style(qapp, theme)

    host = QWidget()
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
        host.close()
        host.deleteLater()
        _pe()


# 9. Sliced QSS Builders & Backward-Compatible build_stylesheet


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
        vq = build_view_stylesheet("light", vkey, preset="linear", density="comfortable")
        assert "QLabel" in vq and "QFrame#Sidebar{" not in vq and "QMainWindow" not in vq and "QStatusBar" not in vq
    assert "QFrame#CoverageBanner" in build_view_stylesheet("dark", "compare")
    assert "QListWidget#TablesSourceList" in build_view_stylesheet("dark", "tables")

    full = build_stylesheet("dark", preset="linear", density="compact")
    for req in ("QMainWindow", "QFrame#Sidebar", "QTableView", "QStatusBar", "QMenu"):
        assert req in full


def test_density_noop_and_reduced_motion_bypass(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    host, apply_fn = _sample_host(640, 400)
    tv = QTableView(host)
    tv.setModel(QStandardItemModel(4, 2, tv))
    delegate = enhance_table_view(tv, theme="light")
    layouts, orig_l = [], tv.doItemsLayout
    tv.doItemsLayout = lambda: (layouts.append(1), orig_l())[1]  # type: ignore[method-assign]
    ctrl = ThemeTransitionController(host)
    try:
        delegate.set_row_height(delegate._row_height)
        apply_table_density(host, "comfortable")
        sync_widget_craft_theme(host, "dark")
        assert layouts == [] and delegate.theme() == "dark"
        apply_table_density(host, "compact")
        assert len(layouts) == 1

        host.show()
        _pe()
        monkeypatch.setattr(theme_transition.QGuiApplication, "platformName", staticmethod(lambda: "windows"))
        monkeypatch.setattr(theme_transition, "_animations_enabled", lambda: False)
        events: list[str] = []
        assert not ctrl.run_transition(
            host, host, lambda: (apply_fn("dark"), events.append("apply"))[1],
            dwm_blend_fn=lambda t: events.append(f"dwm:{t}"),
            on_finished=lambda: events.append("done"),
        )
        assert events == ["apply", "dwm:1.0", "done"] and not ctrl.is_running
        monkeypatch.setattr(theme_transition, "_animations_enabled", lambda: True)
        assert ctrl.run_transition(host, host, lambda: apply_fn("light")) and ctrl.is_running
    finally:
        ctrl.cancel()
        host.close()
        host.deleteLater()
        _pe()


def test_lockstep_repaint_strictly_precedes_dwm_on_every_step(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, apply_fn = _sample_host(640, 400)
    ctrl, events = ThemeTransitionController(host), []
    orig_ov, orig_host = _DissolveOverlay.repaint, host.repaint
    monkeypatch.setattr(_DissolveOverlay, "repaint", lambda self, *a, **kw: (events.append("ov_repaint"), orig_ov(self, *a, **kw))[1])
    monkeypatch.setattr(host, "repaint", lambda *a, **kw: (events.append("win_repaint"), orig_host(*a, **kw))[1])
    try:
        host.show()
        _pe()
        monkeypatch.setattr(theme_transition.QGuiApplication, "platformName", staticmethod(lambda: "windows"))
        monkeypatch.setattr(theme_transition, "_animations_enabled", lambda: True)
        dwm = lambda t: events.append(f"dwm:{t:.2f}")
        done = lambda: events.append("done")
        assert ctrl.run_transition(host, host, lambda: (apply_fn("dark"), events.append("apply"))[1], dwm_blend_fn=dwm, on_finished=done, veil_color="#111216")
        assert events == ["ov_repaint", "dwm:0.20", "apply", "win_repaint", "dwm:0.48"]

        events.clear()
        pt = QPointF(24.0, 24.0)
        for tgt in (host, ctrl._overlay):
            QApplication.postEvent(tgt, QMouseEvent(QEvent.Type.MouseMove, pt, pt, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        time.sleep(0.025)
        ctrl._on_tick(ctrl._generation)
        assert len(events) == 2 and events[0] == "ov_repaint" and events[1].startswith("dwm:")

        events.clear()
        ctrl.finish()
        assert events[0] in ("ov_repaint", "win_repaint") and events[1:] == ["dwm:1.00", "done"] and not ctrl.is_running

        for plat, anim, exp in (("windows", False, ["apply", "win_repaint", "dwm:1.00", "done"]), ("offscreen", True, ["apply", "dwm:1.00", "done"])):
            monkeypatch.setattr(theme_transition.QGuiApplication, "platformName", staticmethod(lambda p=plat: p))
            monkeypatch.setattr(theme_transition, "_animations_enabled", lambda a=anim: a)
            events.clear()
            assert not ctrl.run_transition(host, host, lambda: (apply_fn("light"), events.append("apply"))[1], dwm_blend_fn=dwm, on_finished=done)
            assert events == exp
    finally:
        ctrl.cancel()
        host.close()
        host.deleteLater()
        _pe()


def test_central_palette_synced_synchronously_before_first_repaint(qapp: QApplication, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path, theme="light")
    win = MainWindow(ctx)
    try:
        win_col = lambda: win._central.palette().color(QPalette.ColorRole.Window).name().lower()
        assert win_col() == "#fafafa"
        win.resize(960, 620)
        win.show()
        _pe()
        win._force_theme_animate = True
        for exp in ("#111216", "#fafafa"):
            win._toggle_theme()
            assert win_col() == exp
            win._theme_transition.finish()
            _pe()
    finally:
        win.close()
        win.shutdown()
        _pe()
