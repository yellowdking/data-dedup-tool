"""Atomic VSync-aligned theme switch controller with zero grey fog or snapshot overlays."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QObject, QPoint
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from src.ui.win32_style import flush_win32_gdi


class ThemeTransitionController(QObject):
    """Synchronizes client backing-store repaint + GDI flush strictly before DWM frame update."""

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)

    @property
    def is_running(self) -> bool:
        """Return ``False`` because atomic switches complete synchronously within one frame."""
        return False

    def cancel(self) -> None:
        """Safe no-op preserved for caller and lifecycle compatibility."""

    abort = cancel

    def finish(self) -> None:
        """Safe no-op preserved for caller and lifecycle compatibility."""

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
        """Apply theme mutations atomically, flush client GDI surface, then commit DWM chrome."""
        del target_widget, anchor, duration_ms, force_animate, veil_color

        was_enabled = window.updatesEnabled()
        if was_enabled:
            window.setUpdatesEnabled(False)
        try:
            apply_fn()
        finally:
            if was_enabled:
                window.setUpdatesEnabled(True)

        platform = ""
        try:
            platform = QGuiApplication.platformName().lower()
        except Exception:
            platform = ""

        if window.isVisible() and platform != "offscreen":
            window.repaint()
            flush_win32_gdi()
        else:
            window.update()

        if dwm_blend_fn is not None:
            dwm_blend_fn(1.0)
        if on_finished is not None:
            on_finished()
        return False
