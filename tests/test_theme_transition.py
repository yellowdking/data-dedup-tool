"""Unit & headless UI tests for v2.3.0 smooth theme transitions, Win32 DWM blend,
deferred config saves, and scoped CompareView QSS flushing.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEasingCurve, QPoint, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.core.config import ConfigManager
from src.ui import win32_style
from src.ui.app_context import AppContext
from src.ui.main_window import MainWindow
from src.ui.proxy_style import (
    _SCOPED_QSS_KEY_PROP,
    apply_scoped_view_stylesheet,
    sync_app_palette_and_popups,
)
from src.ui.theme import build_stylesheet, get_palette, set_active_appearance
from src.ui.theme_transition import ThemeTransitionController, ThemeTransitionOverlay
from src.ui.view_compare import CompareView


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-v23-theme-transition", "-platform", "offscreen"])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture(autouse=True)
def _reset_appearance(qapp: QApplication):
    set_active_appearance("linear", "comfortable")
    qapp.setStyleSheet("")
    sync_app_palette_and_popups(qapp, "light", preset="linear", density="comfortable")
    yield
    set_active_appearance("linear", "comfortable")
    qapp.setStyleSheet("")
    sync_app_palette_and_popups(qapp, "light", preset="linear", density="comfortable")
    if hasattr(qapp, win32_style._STYLER_ATTR):
        styler = getattr(qapp, win32_style._STYLER_ATTR, None)
        if styler is not None:
            qapp.removeEventFilter(styler)
        delattr(qapp, win32_style._STYLER_ATTR)


def _wait_until(
    predicate: Callable[[], bool],
    timeout_s: float = 3.0,
    poll_interval: float = 0.01,
) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            QApplication.processEvents()
            return True
        time.sleep(poll_interval)
    QApplication.processEvents()
    return bool(predicate())


def _make_ctx(
    tmp_path: Path,
    *,
    theme: str = "light",
    preset: str = "linear",
    density: str = "comfortable",
) -> AppContext:
    cfg_mgr = ConfigManager(data_dir=tmp_path / "app_data")
    cfg_mgr.config.theme = theme
    cfg_mgr.config.ui_preset = preset
    cfg_mgr.config.table_density = density
    cfg_mgr.save()
    return AppContext(config_manager=cfg_mgr)


def _to_phys_argb(pixmap: QPixmap) -> QImage:
    img = pixmap.toImage()
    if img.format() != QImage.Format.Format_ARGB32_Premultiplied:
        img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(1.0)
    return img


def _pixel_mismatch_count(img_a: QImage, img_b: QImage) -> int:
    if img_a.size() != img_b.size():
        return max(1, img_a.width() * img_a.height())
    if img_a == img_b:
        return 0
    buf_a = bytes(img_a.constBits())
    buf_b = bytes(img_b.constBits())
    mismatches = 0
    for i in range(0, min(len(buf_a), len(buf_b)), 4):
        if buf_a[i : i + 4] != buf_b[i : i + 4]:
            mismatches += 1
    return mismatches


def _sampled_l1_distance(img_a: QImage, img_b: QImage, stride_pixels: int = 16) -> int:
    assert img_a.size() == img_b.size()
    mv_a = memoryview(img_a.constBits())[:: stride_pixels * 4]
    mv_b = memoryview(img_b.constBits())[:: stride_pixels * 4]
    return sum(abs(a - b) for a, b in zip(mv_a, mv_b))


def _build_themed_sample_widget(width: int, height: int) -> tuple[QWidget, Callable[[str], None]]:
    host = QWidget()
    host.resize(width, height)
    layout = QVBoxLayout(host)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(12)

    card = QFrame()
    card.setFrameShape(QFrame.Shape.StyledPanel)
    card_layout = QHBoxLayout(card)
    title = QLabel("Theme Transition Sample")
    btn = QPushButton("Switch")
    card_layout.addWidget(title)
    card_layout.addStretch(1)
    card_layout.addWidget(btn)
    layout.addWidget(card)
    layout.addStretch(1)

    def _apply(theme: str) -> None:
        if theme == "dark":
            host.setStyleSheet(
                "QWidget { background: #111216; color: #F4F4F5; }"
                "QFrame { background: #181A20; border: 1px solid #2A2D37; }"
                "QPushButton { background: #5E6AD2; color: #FFFFFF; padding: 6px 12px; }"
            )
        else:
            host.setStyleSheet(
                "QWidget { background: #FAFAFA; color: #09090B; }"
                "QFrame { background: #FFFFFF; border: 1px solid #E4E4E7; }"
                "QPushButton { background: #18181B; color: #FFFFFF; padding: 6px 12px; }"
            )

    _apply("light")
    return host, _apply


# ======================================================================
# 1. ThemeTransitionOverlay & ThemeTransitionController (1x & 1.5x DPI)
# ======================================================================


@pytest.mark.parametrize("size", [(960, 620), (1281, 801)])
@pytest.mark.parametrize("mode", ["radial", "crossfade"])
def test_overlay_monotonic_progression_and_zero_mismatch_at_t1(
    qapp: QApplication,
    size: tuple[int, int],
    mode: str,
) -> None:
    w, h = size
    host, apply_fn = _build_themed_sample_widget(w, h)
    try:
        host.show()
        QApplication.processEvents()
        old_pm = host.grab()
        apply_fn("dark")
        QApplication.sendPostedEvents(None, 0)
        new_pm = host.grab()

        old_img = _to_phys_argb(old_pm)
        new_img = _to_phys_argb(new_pm)
        assert _sampled_l1_distance(old_img, new_img) > 0

        anchor = QPoint(24, h - 36) if mode == "radial" else None
        overlay = ThemeTransitionOverlay(host)
        overlay.setGeometry(host.rect())
        overlay.set_frames(old_pm, new_pm, anchor=anchor)
        overlay.show()
        overlay.raise_()
        QApplication.processEvents()

        steps = (0.0, 0.25, 0.5, 0.75, 1.0)
        d_old: list[int] = []
        d_new: list[int] = []
        captured: dict[float, QImage] = {}

        for t in steps:
            overlay.set_progress(t)
            overlay.repaint()
            QApplication.processEvents()
            frame_img = _to_phys_argb(overlay.grab())
            captured[t] = frame_img
            d_old.append(_sampled_l1_distance(frame_img, old_img))
            d_new.append(_sampled_l1_distance(frame_img, new_img))

        assert d_old[0] == 0
        assert d_new[-1] == 0
        for idx in range(len(steps) - 1):
            assert d_old[idx] < d_old[idx + 1], f"Non-monotonic d_old at {steps[idx]}->{steps[idx + 1]}: {d_old}"
            assert d_new[idx] > d_new[idx + 1], f"Non-monotonic d_new at {steps[idx]}->{steps[idx + 1]}: {d_new}"

        assert _pixel_mismatch_count(captured[0.0], old_img) == 0
        assert _pixel_mismatch_count(captured[1.0], new_img) == 0

        # Stateless paintEvent parity check after reversing progress (0.8 -> 0.4)
        overlay.set_progress(0.8)
        overlay.repaint()
        overlay.set_progress(0.4)
        overlay.repaint()
        reversed_img = _to_phys_argb(overlay.grab())

        fresh = ThemeTransitionOverlay(host)
        fresh.setGeometry(host.rect())
        fresh.set_frames(old_pm, new_pm, anchor=anchor)
        fresh.show()
        fresh.set_progress(0.4)
        fresh.repaint()
        fresh_img = _to_phys_argb(fresh.grab())
        assert _pixel_mismatch_count(reversed_img, fresh_img) == 0
    finally:
        host.close()
        host.deleteLater()
        QApplication.processEvents()


@pytest.mark.parametrize("size", [(960, 620), (1281, 801)])
def test_mainwindow_force_animate_radial_and_crossfade_zero_mismatch(
    qapp: QApplication,
    tmp_path: Path,
    size: tuple[int, int],
) -> None:
    ctx = _make_ctx(tmp_path, theme="light", preset="linear", density="comfortable")
    win = MainWindow(ctx)
    win._force_theme_animate = True
    try:
        win.resize(*size)
        win.show()
        QApplication.processEvents()

        # 1) Feathered radial reveal via sidebar theme button
        win._toggle_theme()
        assert win._theme_transition.is_running is True
        anim = win._theme_transition._anim
        overlay = win._theme_transition._overlay
        assert anim is not None
        assert overlay is not None
        assert anim.duration() == 240
        assert anim.easingCurve().type() == QEasingCurve.Type.OutCubic
        assert overlay._anchor is not None
        assert overlay.isVisible() is True
        assert overlay.geometry() == win._central.rect()

        # Verify overlay at t=1.0 matches live widgets after cleanup with 0-pixel mismatch
        overlay.set_progress(1.0)
        overlay.repaint()
        overlay_t1_img = _to_phys_argb(overlay.grab())

        assert _wait_until(lambda: not win._theme_transition.is_running, timeout_s=2.0)
        assert win._theme_transition._overlay is None
        assert win._central.findChildren(ThemeTransitionOverlay) == []

        live_dark_img = _to_phys_argb(win._central.grab())
        assert _pixel_mismatch_count(overlay_t1_img, live_dark_img) == 0

        # 2) Cubic crossfade via UI preset change (no anchor)
        win.ctx.set_ui_preset("fluent")
        assert win._theme_transition.is_running is True
        anim2 = win._theme_transition._anim
        overlay2 = win._theme_transition._overlay
        assert anim2 is not None
        assert overlay2 is not None
        assert anim2.duration() == 220
        assert anim2.easingCurve().type() == QEasingCurve.Type.InOutCubic
        assert overlay2._anchor is None

        overlay2.set_progress(1.0)
        overlay2.repaint()
        overlay2_t1_img = _to_phys_argb(overlay2.grab())

        assert _wait_until(lambda: not win._theme_transition.is_running, timeout_s=2.0)
        assert win._theme_transition._overlay is None
        assert win._central.findChildren(ThemeTransitionOverlay) == []

        live_fluent_img = _to_phys_argb(win._central.grab())
        assert _pixel_mismatch_count(overlay2_t1_img, live_fluent_img) == 0
    finally:
        win.close()
        win.shutdown()
        QApplication.processEvents()


# ======================================================================
# 2. Rapid Mid-Flight Reversal (t=0.4 & 10x Consecutive Switches)
# ======================================================================


def test_rapid_mid_flight_reversal_and_ten_consecutive_switches(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    ctx = _make_ctx(tmp_path, theme="light")
    win = MainWindow(ctx)
    win._force_theme_animate = True
    try:
        win.resize(960, 620)
        win.show()
        QApplication.processEvents()
        initial_light_img = _to_phys_argb(win._central.grab())

        # Start light -> dark and reverse mid-flight around t=0.4
        win._toggle_theme()
        assert win._theme_transition.is_running is True
        anim = win._theme_transition._anim
        overlay = win._theme_transition._overlay
        assert anim is not None and overlay is not None
        anim.setCurrentTime(96)  # ~0.4 of 240ms
        QApplication.processEvents()
        assert 0.15 <= overlay._progress <= 0.90

        win._toggle_theme()  # dark -> light reversal
        assert win._theme_transition.is_running is True
        rev_overlay = win._theme_transition._overlay
        assert rev_overlay is not None
        assert rev_overlay is not overlay
        assert rev_overlay._old_img is not None
        # Reversed old frame was captured from the in-flight overlay, not original light
        assert _pixel_mismatch_count(rev_overlay._old_img, initial_light_img) > 0

        assert _wait_until(lambda: not win._theme_transition.is_running, timeout_s=2.0)
        QApplication.processEvents()
        assert win._theme_transition._overlay is None
        assert win._central.findChildren(ThemeTransitionOverlay) == []
        assert win.ctx.config.theme == "light"

        # 10x consecutive rapid switches alternating anchored & unanchored calls
        for i in range(10):
            if i % 2 == 0:
                win._toggle_theme()
            else:
                target = "light" if win.ctx.config.theme == "dark" else "dark"
                win.ctx.set_theme(target, defer_save=True)
            QApplication.processEvents()

        assert _wait_until(lambda: not win._theme_transition.is_running, timeout_s=2.5)
        QApplication.processEvents()
        assert win._theme_transition._overlay is None
        assert win._central.findChildren(ThemeTransitionOverlay) == []
        assert win._applied_appearance_key is not None
        assert win._applied_appearance_key[0] == win.ctx.config.theme

        # Live widgets match a clean forced re-apply with 0-pixel mismatch
        final_img = _to_phys_argb(win._central.grab())
        win._apply_theme(win.ctx.config.theme, force=True)
        QApplication.processEvents()
        reapplied_img = _to_phys_argb(win._central.grab())
        assert _pixel_mismatch_count(final_img, reapplied_img) == 0
    finally:
        win.close()
        win.shutdown()
        QApplication.processEvents()


# ======================================================================
# 3. Immediate abort() Cleanup on resizeEvent, hideEvent & shutdown()
# ======================================================================


def test_mainwindow_abort_on_resize_hide_and_shutdown(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    ctx = _make_ctx(tmp_path, theme="light")
    win = MainWindow(ctx)
    win._force_theme_animate = True
    try:
        win.resize(960, 620)
        win.show()
        QApplication.processEvents()

        # resizeEvent aborts running transition
        win._toggle_theme()
        assert win._theme_transition.is_running is True
        win.resize(1040, 680)
        QApplication.processEvents()
        assert win._theme_transition.is_running is False
        assert win._theme_transition._overlay is None
        assert win._central.findChildren(ThemeTransitionOverlay) == []

        # hideEvent aborts running transition
        win._toggle_theme()
        assert win._theme_transition.is_running is True
        win.hide()
        QApplication.processEvents()
        assert win._theme_transition.is_running is False
        assert win._theme_transition._overlay is None
        assert win._central.findChildren(ThemeTransitionOverlay) == []

        # shutdown() aborts running transition
        win.show()
        QApplication.processEvents()
        win._toggle_theme()
        assert win._theme_transition.is_running is True
        win.shutdown()
        QApplication.processEvents()
        assert win._theme_transition.is_running is False
        assert win._theme_transition._overlay is None
        assert win._central.findChildren(ThemeTransitionOverlay) == []
    finally:
        win.close()
        win.shutdown()
        QApplication.processEvents()


# ======================================================================
# 4. Offscreen / Hidden Default Bypass
# ======================================================================


def test_offscreen_and_hidden_default_bypass(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    ctx = _make_ctx(tmp_path, theme="light")
    win = MainWindow(ctx)
    try:
        # Hidden window bypasses animation even if force flag were enabled
        win._force_theme_animate = True
        assert win.isVisible() is False
        win.ctx.set_theme("dark")
        assert win._theme_transition.is_running is False
        assert win._theme_transition._overlay is None
        assert win._applied_appearance_key == ("dark", "linear", "comfortable")

        # Visible window in offscreen platform without _force_theme_animate swaps synchronously
        win._force_theme_animate = False
        win.resize(960, 620)
        win.show()
        QApplication.processEvents()

        win._toggle_theme()
        assert win._theme_transition.is_running is False
        assert win._theme_transition._overlay is None
        assert win._applied_appearance_key == ("light", "linear", "comfortable")

        # Direct controller fallback when target widget has 0x0 size
        ctrl = ThemeTransitionController()
        zero_widget = QWidget()
        zero_widget.resize(0, 0)
        events: list[str] = []
        started = ctrl.run_transition(
            win,
            zero_widget,
            lambda: events.append("apply"),
            dwm_blend_fn=lambda t: events.append(f"dwm:{t}"),
            on_finished=lambda: events.append("done"),
            force_animate=True,
        )
        assert started is False
        assert events == ["apply", "dwm:1.0", "done"]
        assert ctrl.is_running is False
        zero_widget.deleteLater()
    finally:
        win.close()
        win.shutdown()
        QApplication.processEvents()


# ======================================================================
# 5. Mocked Win11 & Win10 blend_win32_window_theme + sync_win32_theme
# ======================================================================


def _make_mock_win32_env(
    monkeypatch: pytest.MonkeyPatch,
    build: int,
):
    dwm_calls: list[tuple[int, int, int]] = []
    swp_calls: list[tuple[int, int]] = []

    class _MockDwmapi:
        def DwmSetWindowAttribute(self, hwnd, attr, ptr, size):
            dwm_calls.append((int(hwnd), int(attr), int(ptr._obj.value)))
            return 0

    class _MockUser32:
        def IsWindow(self, hwnd):
            return True

        def SetWindowPos(self, hwnd, _after, _x, _y, _cx, _cy, flags):
            swp_calls.append((int(hwnd), int(flags)))
            return True

    monkeypatch.setattr(win32_style, "is_windows_native_platform", lambda: True)
    monkeypatch.setattr(
        win32_style, "_load_win32_dlls", lambda: (_MockDwmapi(), _MockUser32())
    )
    monkeypatch.setattr(win32_style, "_get_windows_build", lambda: build)
    return dwm_calls, swp_calls


def test_win32_blend_mocked_win11_lerp_snap_and_throttling(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dwm_calls, swp_calls = _make_mock_win32_env(monkeypatch, build=22621)
    w = QWidget()
    try:
        w.setAttribute(Qt.WidgetAttribute.WA_WState_Created, True)
        w.show()
        QApplication.processEvents()
        hwnd = int(w.winId())

        p_light = get_palette("light", preset="linear")
        p_dark = get_palette("dark", preset="linear")

        # t = 0.0 -> initial dark_mode=0, corner once, caption/text/border at light
        dwm_calls.clear()
        assert win32_style.blend_win32_window_theme(w, "light", "dark", 0.0) is True
        attrs_t0 = {attr: val for h, attr, val in dwm_calls if h == hwnd}
        assert attrs_t0[win32_style.DWMWA_USE_IMMERSIVE_DARK_MODE] == 0
        assert attrs_t0[win32_style.DWMWA_WINDOW_CORNER_PREFERENCE] == win32_style.DWMWCP_ROUND
        assert attrs_t0[win32_style.DWMWA_CAPTION_COLOR] == win32_style.hex_to_colorref(p_light["win32_caption"])
        assert attrs_t0[win32_style.DWMWA_BORDER_COLOR] == win32_style.hex_to_colorref(p_light["win32_border"])
        assert attrs_t0[win32_style.DWMWA_TEXT_COLOR] == win32_style.hex_to_colorref(p_light["text_primary"])

        # t = 0.25 -> caption & border lerp; dark_mode, corner, text throttled!
        dwm_calls.clear()
        assert win32_style.blend_win32_window_theme(w, "light", "dark", 0.25) is True
        attrs_t25 = {attr: val for h, attr, val in dwm_calls if h == hwnd}
        assert set(attrs_t25.keys()) == {
            win32_style.DWMWA_CAPTION_COLOR,
            win32_style.DWMWA_BORDER_COLOR,
        }
        assert attrs_t25[win32_style.DWMWA_CAPTION_COLOR] == win32_style._lerp_colorref(
            p_light["win32_caption"], p_dark["win32_caption"], 0.25
        )
        assert attrs_t25[win32_style.DWMWA_BORDER_COLOR] == win32_style._lerp_colorref(
            p_light["win32_border"], p_dark["win32_border"], 0.25
        )

        # Repeating identical t=0.25 emits 0 DWM calls (per-attribute throttling)
        dwm_calls.clear()
        assert win32_style.blend_win32_window_theme(w, "light", "dark", 0.25) is True
        assert dwm_calls == []

        # t = 0.5 -> dark_flag flips 0->1 AND DWMWA_TEXT_COLOR snaps contrast-safely to dark
        dwm_calls.clear()
        assert win32_style.blend_win32_window_theme(w, "light", "dark", 0.5) is True
        attrs_t50 = {attr: val for h, attr, val in dwm_calls if h == hwnd}
        assert attrs_t50[win32_style.DWMWA_USE_IMMERSIVE_DARK_MODE] == 1
        assert attrs_t50[win32_style.DWMWA_TEXT_COLOR] == win32_style.hex_to_colorref(
            p_dark["text_primary"]
        )
        assert win32_style.DWMWA_WINDOW_CORNER_PREFERENCE not in attrs_t50

        # t = 0.75 -> dark_mode & text throttled; caption & border continue lerping
        dwm_calls.clear()
        assert win32_style.blend_win32_window_theme(w, "light", "dark", 0.75) is True
        attrs_t75 = {attr: val for h, attr, val in dwm_calls if h == hwnd}
        assert set(attrs_t75.keys()) == {
            win32_style.DWMWA_CAPTION_COLOR,
            win32_style.DWMWA_BORDER_COLOR,
        }

        # t = 1.0 -> final colors & _win32_dwm_theme set
        dwm_calls.clear()
        assert win32_style.blend_win32_window_theme(w, "light", "dark", 1.0) is True
        attrs_t100 = {attr: val for h, attr, val in dwm_calls if h == hwnd}
        assert attrs_t100[win32_style.DWMWA_CAPTION_COLOR] == win32_style.hex_to_colorref(p_dark["win32_caption"])
        assert attrs_t100[win32_style.DWMWA_BORDER_COLOR] == win32_style.hex_to_colorref(p_dark["win32_border"])
        assert w.property(win32_style._DWM_THEME_PROP) == "dark"
        assert w.property(win32_style._DWM_BLEND_CACHE_PROP) is not None
        assert swp_calls == []

        # apply_win32_window_theme clears _win32_dwm_blend_cache
        assert win32_style.apply_win32_window_theme(w, "dark") is True
        assert w.property(win32_style._DWM_BLEND_CACHE_PROP) is None

        # Same-theme preset switch (dark/linear -> dark/fluent) lerps DWMWA_TEXT_COLOR smoothly
        p_fluent_dark = get_palette("dark", preset="fluent")
        dwm_calls.clear()
        assert (
            win32_style.blend_win32_window_theme(
                w,
                "dark",
                "dark",
                0.4,
                from_preset="linear",
                to_preset="fluent",
            )
            is True
        )
        attrs_preset = {attr: val for h, attr, val in dwm_calls if h == hwnd}
        if p_dark["text_primary"] != p_fluent_dark["text_primary"]:
            assert attrs_preset[win32_style.DWMWA_TEXT_COLOR] == win32_style._lerp_colorref(
                p_dark["text_primary"], p_fluent_dark["text_primary"], 0.4
            )
    finally:
        w.close()
        w.deleteLater()
        QApplication.processEvents()


def test_win32_blend_mocked_win10_single_swp_framechanged_and_exclude_widget(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dwm_calls, swp_calls = _make_mock_win32_env(monkeypatch, build=18363)
    w_main = QWidget()
    w_dlg = QWidget()
    try:
        for w in (w_main, w_dlg):
            w.setAttribute(Qt.WidgetAttribute.WA_WState_Created, True)
            w.show()
        QApplication.processEvents()

        # Initialize w_main at light
        assert win32_style.apply_win32_window_theme(w_main, "light") is True
        main_hwnd = int(w_main.winId())
        dlg_hwnd = int(w_dlg.winId())

        # Win10 blend light -> dark across 0.0..1.0 emits exactly ONE SWP_FRAMECHANGED at t=0.5
        dwm_calls.clear()
        swp_calls.clear()
        for step in (0.0, 0.25, 0.49, 0.5, 0.75, 1.0):
            assert win32_style.blend_win32_window_theme(w_main, "light", "dark", step) is True

        main_swp = [c for c in swp_calls if c[0] == main_hwnd]
        assert len(main_swp) == 1
        assert bool(main_swp[0][1] & win32_style.SWP_FRAMECHANGED)
        main_dwm = [c for c in dwm_calls if c[0] == main_hwnd]
        assert len(main_dwm) == 1
        assert main_dwm[0][1:] == (win32_style.DWMWA_USE_IMMERSIVE_DARK_MODE, 1)
        assert w_main.property(win32_style._DWM_THEME_PROP) == "dark"

        # Reset both to light, then verify sync_win32_theme(..., exclude_widget=w_main)
        win32_style.apply_win32_window_theme(w_main, "light")
        win32_style.apply_win32_window_theme(w_dlg, "light")

        # 1) Without styler installed
        dwm_calls.clear()
        styled_count = win32_style.sync_win32_theme("dark", exclude_widget=w_main)
        assert styled_count >= 1
        assert w_dlg.property(win32_style._DWM_THEME_PROP) == "dark"
        assert w_main.property(win32_style._DWM_THEME_PROP) == "light"
        assert any(h == dlg_hwnd for h, _a, _v in dwm_calls)
        assert all(h != main_hwnd for h, _a, _v in dwm_calls)

        # 2) With Win32WindowStyler installed
        styler = win32_style.install_win32_window_styler(qapp, "light")
        assert w_main.property(win32_style._DWM_THEME_PROP) == "light"
        assert w_dlg.property(win32_style._DWM_THEME_PROP) == "light"

        dwm_calls.clear()
        styler_count = win32_style.sync_win32_theme("dark", exclude_widget=w_main)
        assert styler is win32_style.get_win32_window_styler(qapp)
        assert styler_count >= 1
        assert w_dlg.property(win32_style._DWM_THEME_PROP) == "dark"
        assert w_main.property(win32_style._DWM_THEME_PROP) == "light"
        assert any(h == dlg_hwnd for h, _a, _v in dwm_calls)
        assert all(h != main_hwnd for h, _a, _v in dwm_calls)
    finally:
        for w in (w_dlg, w_main):
            w.close()
            w.deleteLater()
        QApplication.processEvents()


# ======================================================================
# 6. AppContext defer_save=True 300ms Debounce Coalescing & close() Flush
# ======================================================================


def test_app_context_defer_save_debounce_and_close_flush(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "app_data"
    cfg_mgr = ConfigManager(data_dir=data_dir)
    save_calls: list[float] = []
    orig_save = cfg_mgr.save

    def _spy_save() -> None:
        save_calls.append(time.monotonic())
        orig_save()

    cfg_mgr.save = _spy_save  # type: ignore[method-assign]
    ctx = AppContext(config_manager=cfg_mgr)
    try:
        save_calls.clear()

        # Default defer_save=False remains synchronous
        ctx.set_theme("dark")
        ctx.set_ui_preset("fluent")
        ctx.set_table_density("compact")
        assert len(save_calls) == 3
        assert ctx._pending_config_save is False

        # defer_save=True coalesces rapid appearance updates into 1 save after ~300ms
        save_calls.clear()
        ctx.set_theme("light", defer_save=True)
        ctx.set_ui_preset("linear", defer_save=True)
        ctx.set_table_density("comfortable", defer_save=True)
        assert len(save_calls) == 0
        assert ctx._pending_config_save is True
        assert ctx._appearance_save_timer is not None
        assert ctx._appearance_save_timer.isActive() is True
        assert ctx._appearance_save_timer.interval() == 300

        assert _wait_until(lambda: len(save_calls) >= 1, timeout_s=2.0)
        assert len(save_calls) == 1
        assert ctx._pending_config_save is False
        assert ctx._appearance_save_timer.isActive() is False

        reloaded = ConfigManager(data_dir=data_dir)
        assert reloaded.config.theme == "light"
        assert reloaded.config.ui_preset == "linear"
        assert reloaded.config.table_density == "comfortable"

        # Calling flush_deferred_config_save when clean is a no-op
        save_calls.clear()
        ctx.flush_deferred_config_save()
        assert len(save_calls) == 0

        # close() flushes pending deferred save synchronously in a single write
        ctx.set_theme("dark", defer_save=True)
        assert ctx._pending_config_save is True
        assert len(save_calls) == 0
        ctx.close()
        assert len(save_calls) == 1
        assert ctx._pending_config_save is False
        assert ctx._appearance_save_timer.isActive() is False

        reloaded_after_close = ConfigManager(data_dir=data_dir)
        assert reloaded_after_close.config.theme == "dark"
    finally:
        ctx.close()
        QApplication.processEvents()


# ======================================================================
# 7. apply_scoped_view_stylesheet on CompareView (Lazy Mode B Flush)
# ======================================================================


def test_apply_scoped_view_stylesheet_on_compare_view_lazy_mode_b(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    ctx = _make_ctx(tmp_path, theme="light")
    view = CompareView(ctx)
    try:
        assert view._mode_stack.currentIndex() == 0
        mode_a = view._mode_stack.widget(0)
        mode_b = view._mode_stack.widget(1)
        assert mode_a is not None and mode_b is not None

        qss_dark = build_stylesheet("dark", preset="linear", density="comfortable")
        key_dark = ("dark", "linear", "comfortable")
        apply_scoped_view_stylesheet(view, qss_dark, key_dark)

        # Outer CompareView stays unstyled; header + Mode A are styled immediately; Mode B stays lazy
        assert view.styleSheet() == ""
        assert view._header.styleSheet() == qss_dark
        assert view._header.property(_SCOPED_QSS_KEY_PROP) == key_dark
        assert mode_a.styleSheet() == qss_dark
        assert mode_a.property(_SCOPED_QSS_KEY_PROP) == key_dark
        assert mode_b.styleSheet() == ""
        assert mode_b.property(_SCOPED_QSS_KEY_PROP) is None

        # Switching to Mode B flushes QSS lazily via _mode_stack.currentChanged
        view._mode_stack.setCurrentIndex(1)
        QApplication.processEvents()
        assert mode_b.styleSheet() == qss_dark
        assert mode_b.property(_SCOPED_QSS_KEY_PROP) == key_dark

        # Updating appearance while on Mode B updates header + Mode B immediately, leaving Mode A stale until visited
        qss_light = build_stylesheet("light", preset="fluent", density="compact")
        key_light = ("light", "fluent", "compact")
        apply_scoped_view_stylesheet(view, qss_light, key_light)

        assert view._header.styleSheet() == qss_light
        assert view._header.property(_SCOPED_QSS_KEY_PROP) == key_light
        assert mode_b.styleSheet() == qss_light
        assert mode_b.property(_SCOPED_QSS_KEY_PROP) == key_light
        assert mode_a.styleSheet() == qss_dark
        assert mode_a.property(_SCOPED_QSS_KEY_PROP) == key_dark

        # Switching back to Mode A flushes the pending QSS
        view._mode_stack.setCurrentIndex(0)
        QApplication.processEvents()
        assert mode_a.styleSheet() == qss_light
        assert mode_a.property(_SCOPED_QSS_KEY_PROP) == key_light

        # Non-CompareView widget uses full view.setStyleSheet(qss)
        plain = QWidget()
        try:
            apply_scoped_view_stylesheet(plain, qss_light, key_light)
            assert plain.styleSheet() == qss_light
        finally:
            plain.deleteLater()
    finally:
        view.shutdown()
        view.close()
        view.deleteLater()
        ctx.close()
        QApplication.processEvents()
