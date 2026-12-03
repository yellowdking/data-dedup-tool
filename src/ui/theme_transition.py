"""Smooth 60fps theme transition overlay & controller for MainWindow.

Provides two GPU-friendly raster transition modes over ``MainWindow._central``:
- **Feathered radial reveal** (240 ms, ``OutCubic``, 130 px logical feather)
  when triggered from an anchor point (such as the sidebar theme button).
- **Cubic crossfade** (220 ms, ``InOutCubic``) when triggered without an anchor
  (appearance preset, table density, or programmatic theme switches).

Physical 1:1 ``QImage`` buffers + inverse device-transform scaling eliminate
Qt6 fractional-DPI bilinear resampling lag at 1.25x / 1.5x scaling and guarantee
0-pixel parity with live widgets at ``t = 1.0``.
"""

from __future__ import annotations

import math
from typing import Callable, Optional

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QObject,
    QPoint,
    QRect,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QImage,
    QPainter,
    QPaintEvent,
    QPixmap,
    QRadialGradient,
    QRegion,
)
from PySide6.QtWidgets import QApplication, QWidget

_RADIAL_DURATION_MS: int = 240
_CROSSFADE_DURATION_MS: int = 220
_RADIAL_FEATHER_LOGICAL: float = 130.0

_OPAQUE_MASK = QColor(255, 255, 255, 255)
_TRANSPARENT_MASK = QColor(255, 255, 255, 0)


def _to_physical_image(pixmap: QPixmap) -> QImage:
    """Convert a grabbed ``QPixmap`` into a 1:1 physical-pixel ``QImage``."""
    img = pixmap.toImage()
    if img.format() != QImage.Format.Format_ARGB32_Premultiplied:
        img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(1.0)
    return img


class ThemeTransitionOverlay(QWidget):
    """Stateless raster transition overlay placed over ``MainWindow._central``."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._old_img: Optional[QImage] = None
        self._new_img: Optional[QImage] = None
        self._scratch: Optional[QImage] = None
        self._anchor: Optional[QPoint] = None
        self._progress: float = 0.0
        self._max_dist_logical: float = 0.0

    def set_frames(
        self,
        old_pixmap: QPixmap,
        new_pixmap: QPixmap,
        *,
        anchor: Optional[QPoint] = None,
    ) -> None:
        """Store 1:1 physical buffers and reset animation progress to ``0.0``."""
        self._old_img = _to_physical_image(old_pixmap)
        self._new_img = _to_physical_image(new_pixmap)
        w = self._new_img.width()
        h = self._new_img.height()
        if (
            self._scratch is None
            or self._scratch.width() != w
            or self._scratch.height() != h
        ):
            self._scratch = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
            self._scratch.setDevicePixelRatio(1.0)
        self._anchor = QPoint(anchor) if anchor is not None else None
        self._progress = 0.0
        self._recompute_logical_radius()

    def _recompute_logical_radius(self) -> None:
        if self._anchor is None:
            self._max_dist_logical = 0.0
            return
        lw = max(1, self.width())
        lh = max(1, self.height())
        cx = float(self._anchor.x())
        cy = float(self._anchor.y())
        self._max_dist_logical = max(
            math.hypot(cx, cy),
            math.hypot(cx - lw, cy),
            math.hypot(cx, cy - lh),
            math.hypot(cx - lw, cy - lh),
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._recompute_logical_radius()

    def set_progress(self, t: float) -> None:
        """Advance transition progress to ``t`` in ``[0.0, 1.0]`` and invalidate minimally."""
        clamped = max(0.0, min(1.0, float(t)))
        prev = self._progress
        if abs(clamped - prev) < 1e-7:
            return
        self._progress = clamped

        if self._anchor is None:
            self.update()
            return

        lw = self.width()
        lh = self.height()
        if lw <= 0 or lh <= 0:
            return

        if self._max_dist_logical <= 0.0:
            self._recompute_logical_radius()
        total_r = self._max_dist_logical + _RADIAL_FEATHER_LOGICAL
        prev_out = prev * total_r
        curr_out = clamped * total_r
        lo_in = min(prev_out, curr_out) - _RADIAL_FEATHER_LOGICAL
        hi_out = max(prev_out, curr_out)

        cx = float(self._anchor.x())
        cy = float(self._anchor.y())
        ox0 = max(0, math.floor(cx - hi_out) - 2)
        oy0 = max(0, math.floor(cy - hi_out) - 2)
        ox1 = min(lw, math.ceil(cx + hi_out) + 2)
        oy1 = min(lh, math.ceil(cy + hi_out) + 2)
        if ox1 <= ox0 or oy1 <= oy0:
            return

        dirty = QRegion(QRect(ox0, oy0, ox1 - ox0, oy1 - oy0))
        if lo_in > 4.0:
            half = max(0, math.floor(lo_in / math.sqrt(2.0)) - 2)
            ix0 = max(0, math.ceil(cx) - half)
            iy0 = max(0, math.ceil(cy) - half)
            ix1 = min(lw, math.floor(cx) + half)
            iy1 = min(lh, math.floor(cy) + half)
            if ix1 > ix0 and iy1 > iy0:
                dirty = dirty - QRegion(QRect(ix0, iy0, ix1 - ix0, iy1 - iy0))

        if not dirty.isEmpty():
            self.update(dirty)

    def _to_physical_rects(
        self,
        region: QRegion,
        sx: float,
        sy: float,
        img_w: int,
        img_h: int,
    ) -> list[QRect]:
        lw = max(1, self.width())
        lh = max(1, self.height())
        rects: list[QRect] = []
        for lr in region:
            px0 = max(0, math.floor(lr.x() * sx))
            py0 = max(0, math.floor(lr.y() * sy))
            rx_end = lr.x() + lr.width()
            ry_end = lr.y() + lr.height()
            px1 = img_w if rx_end >= lw else min(img_w, math.ceil(rx_end * sx))
            py1 = img_h if ry_end >= lh else min(img_h, math.ceil(ry_end * sy))
            if px1 > px0 and py1 > py0:
                rects.append(QRect(px0, py0, px1 - px0, py1 - py0))
        return rects

    @staticmethod
    def _blit_rects(p: QPainter, img: QImage, rects: list[QRect]) -> None:
        iw = img.width()
        ih = img.height()
        for r in rects:
            w = min(r.width(), iw - r.x())
            h = min(r.height(), ih - r.y())
            if w > 0 and h > 0:
                p.drawImage(r.x(), r.y(), img, r.x(), r.y(), w, h)

    def _paint_ring_tile(
        self,
        p: QPainter,
        tile: QRect,
        cx: float,
        cy: float,
        r_inner: float,
        r_outer: float,
    ) -> None:
        assert self._old_img is not None
        assert self._new_img is not None
        assert self._scratch is not None

        rx, ry, rw, rh = tile.x(), tile.y(), tile.width(), tile.height()
        p.drawImage(rx, ry, self._old_img, rx, ry, rw, rh)

        sp = QPainter(self._scratch)
        sp.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        sp.drawImage(0, 0, self._new_img, rx, ry, rw, rh)
        sp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        grad = QRadialGradient(cx - rx, cy - ry, r_outer)
        inner_stop = max(0.0, min(1.0, r_inner / r_outer)) if r_outer > 0.0 else 0.0
        if inner_stop > 0.0:
            grad.setColorAt(0.0, _OPAQUE_MASK)
        grad.setColorAt(inner_stop, _OPAQUE_MASK)
        grad.setColorAt(1.0, _TRANSPARENT_MASK)
        sp.fillRect(0, 0, rw, rh, grad)
        sp.end()

        p.drawImage(rx, ry, self._scratch, 0, 0, rw, rh)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._old_img is None or self._new_img is None:
            return

        p = QPainter(self)
        dt = p.deviceTransform()
        sx = dt.m11() or 1.0
        sy = dt.m22() or 1.0
        p.scale(1.0 / sx, 1.0 / sy)

        img_w = self._new_img.width()
        img_h = self._new_img.height()
        phys_rects = self._to_physical_rects(event.region(), sx, sy, img_w, img_h)
        if not phys_rects:
            return

        t = self._progress
        if t <= 0.0 or self._old_img.size() != self._new_img.size():
            img = self._new_img if t >= 1.0 - 1e-6 else self._old_img
            self._blit_rects(p, img, phys_rects)
            return

        if t >= 1.0 - 1e-6:
            self._blit_rects(p, self._new_img, phys_rects)
            return

        if self._anchor is None:
            for r in phys_rects:
                p.setOpacity(1.0)
                p.drawImage(r.x(), r.y(), self._old_img, r.x(), r.y(), r.width(), r.height())
                p.setOpacity(t)
                p.drawImage(r.x(), r.y(), self._new_img, r.x(), r.y(), r.width(), r.height())
            return

        cx = self._anchor.x() * sx
        cy = self._anchor.y() * sy
        scale = (sx + sy) * 0.5
        feather = _RADIAL_FEATHER_LOGICAL * scale
        max_dist = max(
            math.hypot(cx, cy),
            math.hypot(cx - img_w, cy),
            math.hypot(cx, cy - img_h),
            math.hypot(cx - img_w, cy - img_h),
        )
        r_outer = t * (max_dist + feather)
        r_inner = r_outer - feather

        if r_inner >= max_dist:
            self._blit_rects(p, self._new_img, phys_rects)
            return
        if r_outer <= 0.0:
            self._blit_rects(p, self._old_img, phys_rects)
            return

        inner_sq = QRect()
        if r_inner > 2.0:
            half = max(0, math.floor(r_inner / math.sqrt(2.0)) - 1)
            ix0 = max(0, math.ceil(cx - half))
            iy0 = max(0, math.ceil(cy - half))
            ix1 = min(img_w, math.floor(cx + half))
            iy1 = min(img_h, math.floor(cy + half))
            if ix1 > ix0 and iy1 > iy0:
                inner_sq = QRect(ix0, iy0, ix1 - ix0, iy1 - iy0)

        ox0 = max(0, math.floor(cx - r_outer))
        oy0 = max(0, math.floor(cy - r_outer))
        ox1 = min(img_w, math.ceil(cx + r_outer))
        oy1 = min(img_h, math.ceil(cy + r_outer))
        outer_sq = QRect(ox0, oy0, max(0, ox1 - ox0), max(0, oy1 - oy0))

        for pr in phys_rects:
            if not inner_sq.isEmpty():
                in_part = pr & inner_sq
                if not in_part.isEmpty():
                    p.drawImage(
                        in_part.x(),
                        in_part.y(),
                        self._new_img,
                        in_part.x(),
                        in_part.y(),
                        in_part.width(),
                        in_part.height(),
                    )
                rem_region = QRegion(pr) - QRegion(inner_sq)
            else:
                rem_region = QRegion(pr)

            for sr in rem_region:
                ring_part = sr & outer_sq if not outer_sq.isEmpty() else QRect()
                out_region = (
                    QRegion(sr) - QRegion(ring_part)
                    if not ring_part.isEmpty()
                    else QRegion(sr)
                )
                for out_r in out_region:
                    p.drawImage(
                        out_r.x(),
                        out_r.y(),
                        self._old_img,
                        out_r.x(),
                        out_r.y(),
                        out_r.width(),
                        out_r.height(),
                    )
                if not ring_part.isEmpty():
                    self._paint_ring_tile(p, ring_part, cx, cy, r_inner, r_outer)


class ThemeTransitionController(QObject):
    """Coordinates offscreen bypass, frame capture, mid-flight reversal & cleanup."""

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._generation: int = 0
        self._anim: Optional[QVariantAnimation] = None
        self._overlay: Optional[ThemeTransitionOverlay] = None
        self._dwm_blend_fn: Optional[Callable[[float], None]] = None
        self._on_finished: Optional[Callable[[], None]] = None

    @property
    def is_running(self) -> bool:
        return (
            self._anim is not None
            and self._anim.state() == QAbstractAnimation.State.Running
        )

    def _cleanup_overlay_and_anim(self) -> None:
        anim = self._anim
        self._anim = None
        if anim is not None:
            try:
                anim.stop()
                anim.deleteLater()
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

    def abort(self) -> None:
        """Immediately stop any running animation and remove the overlay."""
        self._generation += 1
        self._cleanup_overlay_and_anim()

    def _on_anim_value(self, gen: int, t: float) -> None:
        if gen != self._generation or self._overlay is None:
            return
        self._overlay.set_progress(t)
        if self._dwm_blend_fn is not None:
            try:
                self._dwm_blend_fn(t)
            except Exception:
                pass

    def _on_anim_finished(self, gen: int) -> None:
        if gen != self._generation:
            return
        if self._overlay is not None:
            self._overlay.set_progress(1.0)
        if self._dwm_blend_fn is not None:
            try:
                self._dwm_blend_fn(1.0)
            except Exception:
                pass
        cb = self._on_finished
        self._cleanup_overlay_and_anim()
        if cb is not None:
            cb()

    def run_transition(
        self,
        window: QWidget,
        target_widget: QWidget,
        apply_fn: Callable[[], None],
        *,
        anchor: Optional[QPoint] = None,
        dwm_blend_fn: Optional[Callable[[float], None]] = None,
        on_finished: Optional[Callable[[], None]] = None,
        force_animate: bool = False,
    ) -> bool:
        """Apply theme via ``apply_fn`` and animate transition when visible & native.

        Returns ``True`` if an animated transition was started, or ``False`` when
        applied synchronously (hidden window or ``offscreen`` platform).
        """
        platform = ""
        try:
            platform = QGuiApplication.platformName().lower()
        except Exception:
            platform = ""

        if (
            not window.isVisible()
            or (platform == "offscreen" and not force_animate)
            or target_widget.width() <= 0
            or target_widget.height() <= 0
        ):
            self.abort()
            apply_fn()
            if dwm_blend_fn is not None:
                dwm_blend_fn(1.0)
            if on_finished is not None:
                on_finished()
            return False

        if self._overlay is not None and self._overlay.isVisible():
            old_pm = self._overlay.grab()
        else:
            old_pm = target_widget.grab()

        self.abort()

        if old_pm.isNull():
            apply_fn()
            if dwm_blend_fn is not None:
                dwm_blend_fn(1.0)
            if on_finished is not None:
                on_finished()
            return False

        was_enabled = window.updatesEnabled()
        if was_enabled:
            window.setUpdatesEnabled(False)
        try:
            apply_fn()
            QApplication.sendPostedEvents(None, 0)
        finally:
            if was_enabled:
                window.setUpdatesEnabled(True)

        new_pm = target_widget.grab()
        overlay = ThemeTransitionOverlay(target_widget)
        overlay.setGeometry(target_widget.rect())
        overlay.set_frames(old_pm, new_pm, anchor=anchor)
        overlay.show()
        overlay.raise_()

        gen = self._generation
        self._overlay = overlay
        self._dwm_blend_fn = dwm_blend_fn
        self._on_finished = on_finished

        duration = _RADIAL_DURATION_MS if anchor is not None else _CROSSFADE_DURATION_MS
        easing = (
            QEasingCurve.Type.OutCubic
            if anchor is not None
            else QEasingCurve.Type.InOutCubic
        )
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(duration)
        anim.setEasingCurve(easing)
        anim.valueChanged.connect(lambda val, g=gen: self._on_anim_value(g, float(val)))
        anim.finished.connect(lambda g=gen: self._on_anim_finished(g))
        self._anim = anim
        anim.start()
        return True
