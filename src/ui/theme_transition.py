"""Minimalist 88ms OutQuad single-snapshot QPixmap opacity dissolve controller."""

from __future__ import annotations

import ctypes
import sys
import weakref
from typing import Callable, Optional

from PySide6.QtCore import QElapsedTimer, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPaintEvent, QPixmap, QResizeEvent
from PySide6.QtWidgets import QWidget

_DISSOLVE_DURATION_MS: int = 88
_TICK_INTERVAL_MS: int = 16


def _animations_enabled() -> bool:
    if sys.platform != "win32":
        return True
    try:
        enabled = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
        return bool(enabled.value) if ok else True
    except Exception:
        return True


def _capture_backing_store_pixmap(window: Optional[QWidget], target: QWidget) -> QPixmap:
    if window is None or not window.isVisible():
        return QPixmap()
    try:
        if QGuiApplication.platformName().lower() == "offscreen":
            return QPixmap()
    except Exception:
        pass
    bs = window.backingStore()
    pd = bs.paintDevice() if bs is not None else None
    if not isinstance(pd, QImage) or pd.isNull():
        return QPixmap()
    dpr = pd.devicePixelRatio()
    tl = target.mapTo(window, QPoint(0, 0))
    phys = QRect(
        int(round(tl.x() * dpr)), int(round(tl.y() * dpr)),
        int(round(target.width() * dpr)), int(round(target.height() * dpr)),
    )
    if phys.width() <= 0 or phys.height() <= 0 or not pd.rect().contains(phys):
        return QPixmap()
    cx, cy = phys.left() + phys.width() // 2, phys.top() + phys.height() // 2
    if ((pd.pixel(cx, cy) >> 24) & 0xFF) == 0:
        return QPixmap()
    sub = pd.copy(phys)
    sub.setDevicePixelRatio(dpr)
    return QPixmap.fromImage(sub)


class _DissolveOverlay(QWidget):
    """Transparent-for-input overlay fading a single snapshot over live widgets."""

    def __init__(self, parent: QWidget, window: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._old_pm: QPixmap = QPixmap()
        self._under_pm: QPixmap = QPixmap()
        self._win_ref: Optional[weakref.ref[QWidget]] = weakref.ref(window) if window is not None else None
        self._veil_color: Optional[QColor] = None
        self._veil_alpha: float = 0.0
        self._opacity: float = 1.0
        self._progress: float = 0.0

    def set_window(self, window: Optional[QWidget]) -> None:
        self._win_ref = weakref.ref(window) if window is not None else None

    def _clear_under(self) -> None:
        if not self._under_pm.isNull():
            self._under_pm = QPixmap()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def set_snapshot(self, old_pm: QPixmap) -> None:
        self._old_pm = old_pm
        self._veil_color = None
        self._veil_alpha = 0.0
        self._opacity, self._progress = 1.0, 0.0
        self._clear_under()

    def set_veil(self, color: Optional[QColor], alpha: float) -> None:
        self._veil_color = color
        self._veil_alpha = max(0.0, min(1.0, float(alpha)))
        self._opacity = 1.0
        self._progress = self._veil_alpha
        self._clear_under()

    def set_opacity(self, opacity: float, *, progress: Optional[float] = None) -> None:
        self._veil_alpha = 0.0
        self._veil_color = None
        clamped = max(0.0, min(1.0, float(opacity)))
        self._opacity = clamped
        self._progress = max(0.0, min(1.0, float(progress))) if progress is not None else (1.0 - clamped)
        if not self._under_pm.isNull() and not self.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent):
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        if not self._under_pm.isNull():
            self._clear_under()
        super().resizeEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self._under_pm.isNull() and self._under_pm.deviceIndependentSize().toSize() != self.size():
            self._clear_under()
        cm = QPainter.CompositionMode
        if self._veil_alpha > 0.0 and self._veil_color is not None and not self._old_pm.isNull():
            painter = QPainter(self)
            painter.setOpacity(1.0)
            painter.drawPixmap(0, 0, self._old_pm)
            veil = QColor(self._veil_color)
            veil.setAlphaF(self._veil_alpha)
            painter.setCompositionMode(cm.CompositionMode_SourceOver)
            painter.fillRect(self.rect(), veil)
            return
        if self._old_pm.isNull() or self._opacity <= 0.0:
            if self.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent) and not self._under_pm.isNull():
                painter = QPainter(self)
                painter.setCompositionMode(cm.CompositionMode_Source)
                painter.drawPixmap(0, 0, self._under_pm)
            return
        painter = QPainter(self)
        if (
            self._under_pm.isNull()
            and 0.0 < self._opacity < 1.0 - 1e-6
            and event.rect().width() >= self.width()
            and event.rect().height() >= self.height()
        ):
            win = self._win_ref() if self._win_ref is not None else None
            parent = self.parentWidget()
            bs = win.backingStore() if win is not None else None
            pe = painter.paintEngine()
            pd = bs.paintDevice() if bs is not None else None
            if pd is not None and parent is not None and (painter.device() is pd or (pe is not None and pe.paintDevice() is pd)):
                cand = _capture_backing_store_pixmap(win, parent)
                if not cand.isNull():
                    self._under_pm = cand
        if not self._under_pm.isNull() and self._opacity < 1.0 - 1e-6:
            painter.setCompositionMode(cm.CompositionMode_Source)
            painter.drawPixmap(0, 0, self._under_pm)
            painter.setCompositionMode(cm.CompositionMode_SourceOver)
        painter.setOpacity(1.0 if self._opacity >= 1.0 - 1e-6 else self._opacity)
        painter.drawPixmap(0, 0, self._old_pm)


ThemeTransitionOverlay = _DissolveOverlay


class ThemeTransitionController(QObject):
    """Coordinates offscreen bypass, single-snapshot capture, and 88ms OutQuad dissolve."""

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._generation: int = 0
        self._running: bool = False
        self._u_start: float = 0.0
        self._duration_ms: int = _DISSOLVE_DURATION_MS
        self._elapsed: QElapsedTimer = QElapsedTimer()
        self._timer: Optional[QTimer] = None
        self._overlay: Optional[_DissolveOverlay] = None
        self._win_ref: Optional[weakref.ref[QWidget]] = None
        self._dwm_blend_fn: Optional[Callable[[float], None]] = None
        self._on_finished: Optional[Callable[[], None]] = None

    @property
    def is_running(self) -> bool:
        return self._running

    def _cleanup(self) -> None:
        self._running = False
        self._u_start = 0.0
        self._win_ref = None
        timer = self._timer
        self._timer = None
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except RuntimeError:
                pass

        overlay = self._overlay
        self._overlay = None
        if overlay is not None:
            try:
                overlay.hide()
                overlay.setParent(None)
                overlay.deleteLater()
            except RuntimeError:
                pass

        self._dwm_blend_fn = None
        self._on_finished = None

    def cancel(self) -> None:
        """Immediately stop any active dissolve and remove the overlay without callbacks."""
        self._generation += 1
        self._cleanup()

    abort = cancel

    def _blend_dwm(self, t: float) -> None:
        if self._dwm_blend_fn is not None:
            try:
                self._dwm_blend_fn(t)
            except Exception:
                pass

    def _apply_progress(self, u: float, *, do_repaint: bool = False) -> float:
        eased = 1.0 - (1.0 - u) ** 2
        if self._overlay is not None:
            self._overlay.set_opacity(1.0 - eased, progress=eased)
            if do_repaint:
                self._overlay.repaint()
        self._blend_dwm(eased)
        return eased

    def finish(self) -> None:
        """Complete the active dissolve at ``t = 1.0`` and fire ``on_finished``."""
        if not self._running:
            return
        ov = self._overlay
        need_win_repaint = True
        if ov is not None:
            ov.set_opacity(0.0, progress=1.0)
            if ov.isVisible() and not ov._under_pm.isNull():
                ov.repaint()
                need_win_repaint = False
        win = self._win_ref() if self._win_ref is not None else None
        dwm_fn = self._dwm_blend_fn
        cb = self._on_finished
        self._generation += 1
        self._cleanup()
        if need_win_repaint and win is not None and win.isVisible():
            win.repaint()
        if dwm_fn is not None:
            try:
                dwm_fn(1.0)
            except Exception:
                pass
        if cb is not None:
            cb()

    def render_frame_at(self, progress: float) -> float:
        """Deterministically evaluate ``OutQuad`` at ``progress`` in ``[0.0, 1.0]``."""
        return self._apply_progress(max(0.0, min(1.0, float(progress))), do_repaint=True)

    def _on_tick(self, gen: int) -> None:
        if gen != self._generation or not self._running:
            return
        u0 = self._u_start
        rem_ms = max(1.0, float(self._duration_ms) * max(0.1, 1.0 - u0))
        u = min(1.0, u0 + (1.0 - u0) * (float(self._elapsed.elapsed()) / rem_ms))
        if u >= 1.0:
            self.finish()
            return
        self._apply_progress(u, do_repaint=True)

    def run_transition(
        self,
        window: QWidget,
        target_widget: QWidget,
        apply_fn: Callable[[], None],
        *,
        anchor: Optional[QPoint] = None,
        duration_ms: Optional[int] = None,
        dwm_blend_fn: Optional[Callable[[float], None]] = None,
        on_finished: Optional[Callable[[], None]] = None,
        force_animate: bool = False,
        veil_color: Optional[str] = None,
    ) -> bool:
        """Apply theme via ``apply_fn`` and dissolve a single old snapshot over live widgets."""
        del anchor  # Preserved in signature for caller compatibility.
        platform = ""
        try:
            platform = QGuiApplication.platformName().lower()
        except Exception:
            platform = ""

        def _sync_apply() -> bool:
            apply_fn()
            if window.isVisible() and platform != "offscreen":
                window.repaint()
            if dwm_blend_fn is not None:
                dwm_blend_fn(1.0)
            if on_finished is not None:
                on_finished()
            return False

        if (
            not window.isVisible()
            or (platform == "offscreen" and not force_animate)
            or (not force_animate and not _animations_enabled())
            or target_widget.width() <= 0
            or target_widget.height() <= 0
        ):
            self.cancel()
            return _sync_apply()

        if self._overlay is not None and self._overlay.isVisible():
            if self._timer is not None:
                try:
                    self._timer.stop()
                except RuntimeError:
                    pass
            self._overlay.raise_()
        old_pm = _capture_backing_store_pixmap(window, target_widget)
        if old_pm.isNull():
            old_pm = target_widget.grab()

        self.cancel()
        if old_pm.isNull():
            return _sync_apply()

        eff_duration = (
            _DISSOLVE_DURATION_MS if duration_ms is None else max(1, int(duration_ms))
        )
        is_live_win = platform != "offscreen" and not force_animate
        overlay = _DissolveOverlay(target_widget, window=window)
        overlay.setGeometry(target_widget.rect())
        overlay.set_snapshot(old_pm)
        overlay.show()
        overlay.raise_()

        gen = self._generation
        self._running = True
        self._duration_ms = eff_duration
        self._overlay = overlay
        self._win_ref = weakref.ref(window)
        self._dwm_blend_fn = dwm_blend_fn
        self._on_finished = on_finished

        if is_live_win and veil_color:
            qc = QColor(veil_color)
            if qc.isValid():
                overlay.set_veil(qc, 0.20)
                overlay.repaint()
                self._blend_dwm(0.20)

        was_enabled = window.updatesEnabled()
        if was_enabled:
            window.setUpdatesEnabled(False)
        try:
            apply_fn()
        finally:
            if was_enabled:
                window.setUpdatesEnabled(True)
        overlay.raise_()

        if is_live_win:
            u0 = 0.28
            eased0 = 1.0 - (1.0 - u0) ** 2
            overlay.set_opacity(1.0 - eased0, progress=eased0)
            window.repaint()
            self._blend_dwm(eased0)
            self._u_start = u0
        else:
            overlay.set_opacity(1.0, progress=0.0)
            self._blend_dwm(0.0)
            self._u_start = 0.0

        self._elapsed.restart()
        timer = QTimer(self)
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.setInterval(_TICK_INTERVAL_MS)
        timer.timeout.connect(lambda g=gen: self._on_tick(g))
        self._timer = timer
        timer.start()
        return True
