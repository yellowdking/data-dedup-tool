"""Global deterministic Fusion proxy style eliminating all QSS indicator defects."""

from __future__ import annotations

import weakref
from functools import lru_cache
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox, QDialog, QFrame, QGroupBox,
    QMenu, QProxyStyle, QSplitterHandle, QStackedWidget, QStyle, QStyleFactory, QStyleOption,
    QStyleOptionComboBox, QStyleOptionComplex, QStyleOptionHeader, QStyleOptionSpinBox,
    QTabWidget, QToolTip, QWidget,
)

import src.ui.theme as _theme_mod
from src.ui.icons import paint_icon
from src.ui.native_style import (
    bump_appearance_epoch, draw_native_complex_control, draw_native_control, draw_native_primitive,
    native_pixel_metric, native_size_from_contents, native_sub_control_rect, polish_native_widget,
)
from src.ui.theme import build_stylesheet, get_active_density, get_active_preset, get_palette

try:
    from src.ui.theme import build_popup_stylesheet, build_tabbar_stylesheet
except ImportError:
    build_popup_stylesheet = None  # type: ignore[assignment]
    build_tabbar_stylesheet = None  # type: ignore[assignment]

_STYLE_ATTR = "_app_proxy_style"
_POPUP_STYLER_ATTR = "_theme_popup_styler"
_PALETTE_KEY_ATTR = "_applied_palette_key"
_STYLED_KEY_PROP = "_styled_appearance_key"
_SCOPED_QSS_KEY_PROP = "_scoped_qss_key"
_SCOPED_STACK_HOOKED_ATTR = "_scoped_stack_hooked"
_SCOPED_PENDING_QSS_ATTR = "_scoped_pending_qss"
_SCOPED_PENDING_KEY_ATTR = "_scoped_pending_key"
_SCOPED_SHOW_HOOKED_ATTR = "_scoped_show_hooked"
_SHOW_FILTER_ATTR = "_scoped_show_filter"

_EV_SHOW = QEvent.Type.Show
_EV_POLISH = QEvent.Type.Polish
_EV_SHOW_TO_PARENT = QEvent.Type.ShowToParent
_WT_MASK = Qt.WindowType.WindowType_Mask
_WT_POPUP = Qt.WindowType.Popup
_WT_TOOLTIP = Qt.WindowType.ToolTip
_PE = QStyle.PrimitiveElement
_PE_FOCUS_RECT = _PE.PE_FrameFocusRect
_PE_FRAME_TAB = _PE.PE_FrameTabWidget
_PE_CHECKBOX = _PE.PE_IndicatorCheckBox
_PE_ITEM_CHECK = _PE.PE_IndicatorItemViewItemCheck
_PE_RADIO = _PE.PE_IndicatorRadioButton
_PE_ARROW_DOWN = _PE.PE_IndicatorArrowDown
_PE_SPIN_UP = _PE.PE_IndicatorSpinUp
_PE_SPIN_DOWN = _PE.PE_IndicatorSpinDown
_PE_MENU_CHECK = _PE.PE_IndicatorMenuCheckMark
_PE_HEADER_ARROW = _PE.PE_IndicatorHeaderArrow
_PE_BRANCH = _PE.PE_IndicatorBranch
_ARROW_ICONS = {
    _PE_ARROW_DOWN: "chevron-down",
    _PE.PE_IndicatorArrowUp: "chevron-up",
    _PE.PE_IndicatorArrowLeft: "chevron-left",
    _PE.PE_IndicatorArrowRight: "chevron-right",
}
_CE_SPLITTER = QStyle.ControlElement.CE_Splitter
_SF = QStyle.StateFlag
_SF_ENABLED = _SF.State_Enabled
_SF_ON = _SF.State_On
_SF_NO_CHANGE = _SF.State_NoChange
_SF_OVER = _SF.State_MouseOver
_SF_SUNKEN = _SF.State_Sunken
_SF_FOCUS = _SF.State_HasFocus
_SF_CHILDREN = _SF.State_Children
_SF_OPEN = _SF.State_Open
_SF_HORIZ = _SF.State_Horizontal
_PM = QStyle.PixelMetric
_PM_IND_SET = frozenset((_PM.PM_IndicatorWidth, _PM.PM_IndicatorHeight, _PM.PM_ExclusiveIndicatorWidth, _PM.PM_ExclusiveIndicatorHeight))
_PM_MENU_IND = _PM.PM_MenuButtonIndicator
_PM_FOCUS_SET = frozenset((_PM.PM_FocusFrameHMargin, _PM.PM_FocusFrameVMargin))
_SH = QStyle.StyleHint
_SH_ZERO_SET = frozenset((_SH.SH_EtchDisabledText, _SH.SH_DrawMenuBarSeparator))
_SH_ITEM_DEC = _SH.SH_ItemView_ShowDecorationSelected
_SORT_DOWN = QStyleOptionHeader.SortIndicator.SortDown


def _resolve_combobox_outer_bg(widget: QWidget, p: dict[str, str]) -> QColor:
    """Walk ancestors to resolve the painted background behind a QComboBox corner."""
    cur = widget.parentWidget()
    while cur is not None:
        if cur.property("summaryStrip"):
            return QColor(p["bg_surface_alt"])
        if (
            cur.property("card")
            or cur.property("statCard")
            or cur.property("sourceCard")
            or isinstance(cur, QGroupBox)
            or (isinstance(cur, QTabWidget) and not cur.property("borderless"))
        ):
            return QColor(p["bg_surface"])
        if cur.objectName() == "PageHeaderBar" or cur.isWindow():
            return QColor(p["bg_window"])
        cur = cur.parentWidget()
    return QColor(p["bg_window"])


def _control_box_rect(r, inset: float) -> QRectF:
    side = min(16.0, float(min(r.width(), r.height())))
    if side < 8.0:
        side = 14.0
    return QRectF(r.x() + (r.width() - side) * 0.5, r.y() + (r.height() - side) * 0.5, side, side).adjusted(inset, inset, -inset, -inset)


class AppProxyStyle(QProxyStyle):
    """Deterministic Fusion-based proxy style with theme-aware vector controls."""

    def __init__(self, theme: str = "light", base_style: str = "Fusion") -> None:
        base = QStyleFactory.create(base_style)
        super().__init__(base if base is not None else base_style)
        self._theme: str = "dark" if theme == "dark" else "light"

    def theme(self) -> str:
        return self._theme

    def set_theme(self, theme: str) -> None:
        self._theme = "dark" if theme == "dark" else "light"
        bump_appearance_epoch()

    def polish(self, arg) -> None:  # type: ignore[override]
        super().polish(arg)
        if isinstance(arg, QWidget):
            polish_native_widget(arg, self._theme)

    def _palette(self) -> dict[str, str]:
        return get_palette(self._theme)

    def _arrow_color(self, option: QStyleOption, widget: Optional[QWidget]) -> QColor:
        p = self._palette()
        if not bool(option.state & _SF_ENABLED):
            return QColor(p["text_muted"])
        if widget is not None:
            try:
                variant = str(widget.property("variant") or "")
            except RuntimeError:
                variant = ""
            if variant == "primary":
                return QColor(p["cta_text"])
            if variant in ("danger", "success", "accent"):
                return QColor("#FFFFFF")
        hovered = bool(option.state & (_SF_OVER | _SF_SUNKEN))
        return QColor(p["text_primary"] if hovered else p["text_secondary"])

    def _draw_checkbox(
        self, option: QStyleOption, painter: QPainter, *, is_item_view: bool = False
    ) -> None:
        p = self._palette()
        box = _control_box_rect(option.rect, 0.5)
        enabled = bool(option.state & _SF_ENABLED)
        checked = bool(option.state & _SF_ON)
        indeterminate = bool(option.state & _SF_NO_CHANGE)
        hovered = bool(option.state & _SF_OVER)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if checked or indeterminate:
            if not enabled:
                fill = QColor(p["btn_disabled_bg"])
                border = QColor(p.get("ctrl_disabled_border", p["btn_disabled_border"]))
                glyph_col = QColor(p.get("ctrl_disabled_glyph", p["btn_disabled_text"]))
            else:
                fill = QColor(p["accent_hover"] if hovered else p["accent"])
                border, glyph_col = fill, QColor("#FFFFFF")

            painter.setPen(QPen(border, 1.0))
            painter.setBrush(QBrush(fill))
            painter.drawRoundedRect(box, 4.0, 4.0)
            painter.setPen(
                QPen(glyph_col, 1.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if indeterminate:
                y_mid = box.center().y()
                painter.drawLine(
                    QPointF(box.left() + box.width() * 0.25, y_mid),
                    QPointF(box.right() - box.width() * 0.25, y_mid),
                )
            else:
                ck = QPainterPath()
                ck.moveTo(box.left() + box.width() * 0.22, box.top() + box.height() * 0.53)
                ck.lineTo(box.left() + box.width() * 0.43, box.top() + box.height() * 0.74)
                ck.lineTo(box.left() + box.width() * 0.79, box.top() + box.height() * 0.28)
                painter.drawPath(ck)
        else:
            if not enabled:
                fill = QColor(p["btn_disabled_bg"])
                border = QColor(p.get("ctrl_disabled_border", p["btn_disabled_border"]))
            else:
                fill = QColor(p["bg_surface"] if is_item_view else p["bg_input"])
                border = QColor(p["accent"] if hovered else p.get("ctrl_border", p["border_strong"]))
            painter.setPen(QPen(border, 1.25))
            painter.setBrush(QBrush(fill))
            painter.drawRoundedRect(box, 4.0, 4.0)
        painter.restore()

    def _draw_radio(self, option: QStyleOption, painter: QPainter) -> None:
        p = self._palette()
        circle = _control_box_rect(option.rect, 0.6)
        enabled = bool(option.state & _SF_ENABLED)
        checked = bool(option.state & _SF_ON)
        hovered = bool(option.state & _SF_OVER)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if checked:
            if not enabled:
                fill = QColor(p["btn_disabled_bg"])
                border = QColor(p.get("ctrl_disabled_border", p["btn_disabled_border"]))
                dot = QColor(p.get("ctrl_disabled_glyph", p["btn_disabled_text"]))
            else:
                fill = QColor(p["accent_hover"] if hovered else p["accent"])
                border, dot = fill, QColor("#FFFFFF")
            painter.setPen(QPen(border, 1.0))
            painter.setBrush(QBrush(fill))
            painter.drawEllipse(circle)
            dot_r = circle.width() * 0.21
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(dot))
            painter.drawEllipse(circle.center(), dot_r, dot_r)
        else:
            if not enabled:
                fill = QColor(p["btn_disabled_bg"])
                border = QColor(p.get("ctrl_disabled_border", p["btn_disabled_border"]))
            else:
                fill = QColor(p["bg_input"])
                border = QColor(p["accent"] if hovered else p.get("ctrl_border", p["border_strong"]))
            painter.setPen(QPen(border, 1.25))
            painter.setBrush(QBrush(fill))
            painter.drawEllipse(circle)
        painter.restore()

    def _draw_chevron(
        self, icon_name: str, rect: QRectF, painter: QPainter, color: QColor,
        max_side: float = 12.0, min_side: float = 8.0, stroke_width: float = 1.6,
    ) -> None:
        avail = min(rect.width(), rect.height())
        side = min(max_side, max(min_side, avail)) if avail >= min_side else max(4.0, avail)
        paint_icon(painter, icon_name, QRectF(rect.center().x() - side * 0.5, rect.center().y() - side * 0.5, side, side), color, stroke_width=stroke_width)

    def _draw_combobox_arrow_bg(
        self, option: QStyleOption, painter: QPainter, widget: QComboBox
    ) -> None:
        """Erase Fusion's drop-down bevel and restore crisp outer corner + border."""
        p = self._palette()
        enabled = bool(option.state & _SF_ENABLED)
        hovered = bool(option.state & _SF_OVER) or widget.underMouse()
        focused = bool(option.state & _SF_FOCUS) or widget.hasFocus()
        fill_col = QColor(p["bg_input"] if enabled else p["bg_surface_alt"])
        if not enabled:
            border_col = QColor(p["border_subtle"])
        elif focused:
            border_col = QColor(p["accent"])
        elif hovered:
            border_col = QColor(p["border_strong"])
        else:
            border_col = QColor(p["border_default"])
        bg_col = _resolve_combobox_outer_bg(widget, p)

        wr = widget.rect()
        outer_r = 7.0 if get_active_preset() == "fluent" else 6.0
        border_rect = QRectF(
            0.5, 0.5, max(1.0, float(wr.width()) - 1.0), max(1.0, float(wr.height()) - 1.0)
        )
        stroke_r = max(0.0, outer_r - 0.5)

        opt_cb = QStyleOptionComboBox()
        widget.initStyleOption(opt_cb)
        sc_arrow = self.subControlRect(
            QStyle.ComplexControl.CC_ComboBox, opt_cb, QStyle.SubControl.SC_ComboBoxArrow, widget
        )
        sc_edit = self.subControlRect(
            QStyle.ComplexControl.CC_ComboBox, opt_cb, QStyle.SubControl.SC_ComboBoxEditField, widget
        )
        arrow_left = float(sc_arrow.left()) if sc_arrow.isValid() else float(option.rect.left() - 4)
        min_x = float(sc_edit.right() + 1) if (widget.isEditable() and sc_edit.isValid()) else 2.0
        left_x = max(min_x, min(float(option.rect.left() - 6), arrow_left - 1.0))
        right_clip = QRectF(left_x, 0.0, max(1.0, float(wr.width()) - left_x), float(wr.height()))

        right_path, body_path = QPainterPath(), QPainterPath()
        right_path.addRect(right_clip)
        body_path.addRoundedRect(border_rect, stroke_r, stroke_r)
        outside_path = right_path.subtracted(body_path)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setClipRect(right_clip, Qt.ClipOperation.IntersectClip)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(bg_col))
        painter.drawPath(outside_path)
        painter.setBrush(QBrush(fill_col))
        painter.drawPath(body_path)
        painter.setPen(QPen(border_col, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(border_rect, stroke_r, stroke_r)
        painter.restore()

    def _draw_spin_bg(
        self,
        element: QStyle.PrimitiveElement,
        option: QStyleOption,
        painter: QPainter,
        widget: QAbstractSpinBox,
    ) -> QRectF:
        p = self._palette()
        enabled = bool(option.state & _SF_ENABLED)
        hovered = bool(option.state & _SF_OVER)
        fill_col = QColor(
            p["bg_surface_alt"] if not enabled else (p["bg_hover"] if hovered else p["bg_input"])
        )
        wr = widget.rect()
        opt_sb = QStyleOptionSpinBox()
        widget.initStyleOption(opt_sb)
        up_rect = self.subControlRect(
            QStyle.ComplexControl.CC_SpinBox, opt_sb, QStyle.SubControl.SC_SpinBoxUp, widget
        )
        le = widget.lineEdit()
        le_right = float(le.geometry().right()) if le is not None else 0.0
        left_x = max(2.0, min(float(option.rect.left() - 4), le_right))
        if up_rect.isValid():
            left_x = max(left_x, float(up_rect.left()))
        right_x = float(wr.width() - 1.0)
        mid_y = float(wr.height()) * 0.5
        if element == _PE_SPIN_UP:
            cover = QRectF(left_x, 1.0, max(10.0, right_x - left_x), max(4.0, mid_y - 1.0))
        else:
            cover = QRectF(left_x, mid_y, max(10.0, right_x - left_x), max(4.0, wr.height() - mid_y - 1.0))
        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(
            QRectF(1.0, 1.0, max(2.0, wr.width() - 2.0), max(2.0, wr.height() - 2.0)), 3.5, 3.5
        )
        painter.setClipPath(clip)
        painter.fillRect(cover, fill_col)
        painter.setPen(QPen(QColor(p["border_subtle"]), 1.0))
        painter.drawLine(QPointF(left_x, cover.top() + 0.5), QPointF(left_x, cover.bottom() - 0.5))
        if element == _PE_SPIN_DOWN:
            painter.drawLine(QPointF(left_x, mid_y), QPointF(right_x - 1.0, mid_y))
        painter.restore()
        return cover

    def drawPrimitive(
        self,
        element: QStyle.PrimitiveElement,
        option: QStyleOption,
        painter: QPainter,
        widget: Optional[QWidget] = None,
    ) -> None:
        if element == _PE_FOCUS_RECT:
            return

        if element == _PE_FRAME_TAB:
            if widget is not None and bool(widget.property("borderless")):
                return
            p = self._palette()
            r = QRectF(option.rect).adjusted(0.5, 0.5, -0.5, -0.5)
            if r.width() > 1.0 and r.height() > 1.0:
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(QPen(QColor(p["border_default"]), 1.0))
                painter.setBrush(QBrush(QColor(p["bg_surface"])))
                painter.drawRoundedRect(r, 7.5, 7.5)
                painter.restore()
            return

        if element == _PE_CHECKBOX:
            self._draw_checkbox(option, painter, is_item_view=False)
            return
        if element == _PE_ITEM_CHECK:
            self._draw_checkbox(option, painter, is_item_view=True)
            return
        if element == _PE_RADIO:
            self._draw_radio(option, painter)
            return

        icon_name = _ARROW_ICONS.get(element)
        if icon_name is not None:
            if element == _PE_ARROW_DOWN and isinstance(widget, QComboBox):
                self._draw_combobox_arrow_bg(option, painter, widget)
            self._draw_chevron(
                icon_name,
                QRectF(option.rect),
                painter,
                self._arrow_color(option, widget),
                max_side=11.5,
                stroke_width=1.6,
            )
            return

        if element == _PE_SPIN_UP or element == _PE_SPIN_DOWN:
            chev_rect = (
                self._draw_spin_bg(element, option, painter, widget)
                if isinstance(widget, QAbstractSpinBox)
                else QRectF(option.rect)
            )
            self._draw_chevron(
                "chevron-up" if element == _PE_SPIN_UP else "chevron-down",
                chev_rect,
                painter,
                self._arrow_color(option, widget),
                max_side=9.0,
                min_side=8.0,
                stroke_width=1.55,
            )
            return

        if element == _PE_MENU_CHECK:
            p = self._palette()
            enabled = bool(option.state & _SF_ENABLED)
            col = QColor(p["accent"] if enabled else p["text_muted"])
            self._draw_chevron("check", QRectF(option.rect), painter, col, max_side=13.0, stroke_width=1.8)
            return

        if element == _PE_HEADER_ARROW:
            p = self._palette()
            icon_name = "chevron-down"
            if isinstance(option, QStyleOptionHeader) and option.sortIndicator == _SORT_DOWN:
                icon_name = "chevron-up"
            self._draw_chevron(
                icon_name, QRectF(option.rect), painter, QColor(p["accent"]), max_side=10.5, stroke_width=1.7
            )
            return

        if element == _PE_BRANCH:
            if bool(option.state & _SF_CHILDREN):
                p = self._palette()
                col = QColor(p["text_primary"] if (option.state & _SF_OVER) else p["text_secondary"])
                icon_name = "chevron-down" if (option.state & _SF_OPEN) else "chevron-right"
                self._draw_chevron(icon_name, QRectF(option.rect), painter, col, max_side=12.0, stroke_width=1.6)
            return

        if draw_native_primitive(self, element, option, painter, widget, self._theme):
            return

        super().drawPrimitive(element, option, painter, widget)

    def drawControl(
        self,
        element: QStyle.ControlElement,
        option: QStyleOption,
        painter: QPainter,
        widget: Optional[QWidget] = None,
    ) -> None:
        if element == _CE_SPLITTER:
            p = self._palette()
            r = QRectF(option.rect)
            hovered = bool(option.state & _SF_OVER)
            painter.save()
            if hovered:
                painter.fillRect(r, QColor(p["accent_soft"]))
            painter.setPen(QPen(QColor(p["accent"] if hovered else p["border_subtle"]), 1.0))
            if bool(option.state & _SF_HORIZ):
                x = float(int(r.center().x())) + 0.5
                y0 = r.top() + 4.0
                painter.drawLine(QPointF(x, y0), QPointF(x, max(y0, r.bottom() - 4.0)))
            else:
                y = float(int(r.center().y())) + 0.5
                x0 = r.left() + 4.0
                painter.drawLine(QPointF(x0, y), QPointF(max(x0, r.right() - 4.0), y))
            painter.restore()
            return
        if draw_native_control(self, element, option, painter, widget, self._theme):
            return
        super().drawControl(element, option, painter, widget)

    def drawComplexControl(
        self, control: QStyle.ComplexControl, option: QStyleOptionComplex,
        painter: QPainter, widget: Optional[QWidget] = None,
    ) -> None:
        if draw_native_complex_control(self, control, option, painter, widget, self._theme):
            return
        super().drawComplexControl(control, option, painter, widget)

    def sizeFromContents(
        self, ct: QStyle.ContentsType, option: QStyleOption,
        contentsSize: QSize, widget: Optional[QWidget] = None,
    ) -> QSize:
        res = native_size_from_contents(self, ct, option, contentsSize, widget, self._theme)
        return res if res is not None else super().sizeFromContents(ct, option, contentsSize, widget)

    def subControlRect(
        self, cc: QStyle.ComplexControl, option: QStyleOptionComplex,
        sc: QStyle.SubControl, widget: Optional[QWidget] = None,
    ) -> QRect:
        res = native_sub_control_rect(self, cc, option, sc, widget)
        return res if res is not None else super().subControlRect(cc, option, sc, widget)

    def pixelMetric(
        self, metric: QStyle.PixelMetric, option: Optional[QStyleOption] = None, widget: Optional[QWidget] = None,
    ) -> int:
        if metric in _PM_IND_SET:
            return 16
        if metric == _PM_MENU_IND:
            return 14
        if metric in _PM_FOCUS_SET:
            return 0
        res = native_pixel_metric(metric, option, widget)
        return res if res is not None else super().pixelMetric(metric, option, widget)

    def styleHint(
        self, hint: QStyle.StyleHint, option: Optional[QStyleOption] = None,
        widget: Optional[QWidget] = None, returnData=None,
    ) -> int:
        if hint in _SH_ZERO_SET:
            return 0
        if hint == _SH_ITEM_DEC:
            return 1
        return super().styleHint(hint, option, widget, returnData)


def install_app_style(app: QApplication, theme: str = "light") -> AppProxyStyle:
    """Install (or update) ``AppProxyStyle`` on ``app``."""
    existing = getattr(app, _STYLE_ATTR, None)
    if isinstance(existing, AppProxyStyle):
        existing.set_theme(theme)
        return existing
    proxy = AppProxyStyle(theme=theme, base_style="Fusion")
    app.setStyle(proxy)
    setattr(app, _STYLE_ATTR, proxy)
    return proxy


def sync_app_style_theme(theme: str) -> None:
    """Update the active ``AppProxyStyle`` theme if installed."""
    app = QApplication.instance()
    if isinstance(app, QApplication):
        proxy = getattr(app, _STYLE_ATTR, None)
        if isinstance(proxy, AppProxyStyle):
            proxy.set_theme(theme)


def _normalize_appearance_args(
    theme: str = "light", preset: Optional[str] = None, density: Optional[str] = None,
) -> tuple[str, str, str]:
    norm = "dark" if theme == "dark" else "light"
    eff_preset = get_active_preset() if preset is None else ("fluent" if str(preset).strip().lower() == "fluent" else "linear")
    eff_density = get_active_density() if density is None else ("compact" if str(density).strip().lower() == "compact" else "comfortable")
    return norm, eff_preset, eff_density


@lru_cache(maxsize=8)
def _build_qpalette_cached(norm_theme: str, eff_preset: str) -> QPalette:
    p = get_palette(norm_theme, preset=eff_preset)
    pal = QPalette()
    cr, cg = QPalette.ColorRole, QPalette.ColorGroup
    win_col, base_col = QColor(p["bg_window"]), QColor(p["bg_input"])
    alt_col, surf_col = QColor(p["bg_surface_alt"]), QColor(p["bg_surface"])
    fg_col, dis_fg = QColor(p["text_primary"]), QColor(p["btn_disabled_text"])
    dis_bg, accent_col = QColor(p["btn_disabled_bg"]), QColor(p["accent"])
    ph_col = QColor(p["text_muted"])

    active_roles = (
        (cr.Window, win_col), (cr.WindowText, fg_col), (cr.Base, base_col),
        (cr.AlternateBase, alt_col), (cr.ToolTipBase, surf_col), (cr.ToolTipText, fg_col),
        (cr.Text, fg_col), (cr.Button, surf_col), (cr.ButtonText, fg_col),
        (cr.Highlight, accent_col), (cr.HighlightedText, QColor("#FFFFFF")),
        (cr.PlaceholderText, ph_col),
    )
    for group in (cg.Active, cg.Inactive):
        for role, col in active_roles:
            pal.setColor(group, role, col)

    disabled_roles = (
        (cr.Window, win_col), (cr.WindowText, dis_fg), (cr.Base, alt_col),
        (cr.AlternateBase, alt_col), (cr.ToolTipBase, surf_col), (cr.ToolTipText, dis_fg),
        (cr.Text, dis_fg), (cr.Button, dis_bg), (cr.ButtonText, dis_fg),
        (cr.Highlight, alt_col), (cr.HighlightedText, dis_fg), (cr.PlaceholderText, dis_fg),
    )
    for role, col in disabled_roles:
        pal.setColor(cg.Disabled, role, col)
    return pal


def build_qpalette(theme: str = "light", preset: Optional[str] = None) -> QPalette:
    """Build a native ``QPalette`` mapped cleanly from ``get_palette(theme, preset)``."""
    norm, eff_preset, _ = _normalize_appearance_args(theme, preset, None)
    return QPalette(_build_qpalette_cached(norm, eff_preset))


class ThemePopupStyler(QObject):
    """Lazy Polish/Show event filter styling top-level ``QDialog`` / ``QMenu`` and tooltips."""

    def __init__(
        self,
        app: QApplication,
        theme: str = "light",
        *,
        preset: Optional[str] = None,
        density: Optional[str] = None,
    ) -> None:
        super().__init__(app)
        self._app = app
        self._theme = ""
        self._preset = ""
        self._density = ""
        self._key = ""
        self._palette = QPalette()
        self.set_appearance(theme, preset=preset, density=density)
        app.installEventFilter(self)

    @property
    def appearance_key(self) -> str:
        return self._key

    def set_appearance(
        self,
        theme: str,
        *,
        preset: Optional[str] = None,
        density: Optional[str] = None,
    ) -> bool:
        """Update target appearance key and refresh any currently visible popups."""
        norm, eff_preset, eff_density = _normalize_appearance_args(theme, preset, density)
        new_key = f"{norm}|{eff_preset}|{eff_density}"
        if new_key == self._key:
            return False
        self._theme, self._preset, self._density, self._key = norm, eff_preset, eff_density, new_key
        self._palette = build_qpalette(norm, preset=eff_preset)
        for widget in self._app.topLevelWidgets():
            if widget.isVisible():
                self.style_widget(widget)
        return True

    def _resolve_popup_qss(self, kind: str) -> str:
        fn = build_popup_stylesheet if callable(build_popup_stylesheet) else getattr(
            _theme_mod, "build_popup_stylesheet", None
        )
        if callable(fn):
            return fn(self._theme, kind, preset=self._preset, density=self._density)
        return build_stylesheet(self._theme, preset=self._preset, density=self._density)

    def style_widget(self, widget: QWidget) -> bool:
        """Apply cached QSS & palette to a popup/dialog if its appearance key is stale."""
        if not isinstance(widget, QWidget):
            return False
        is_menu = isinstance(widget, QMenu)
        is_dialog = isinstance(widget, QDialog) and widget.isWindow()
        win_type = (widget.windowFlags() & _WT_MASK) if not (is_menu or is_dialog) else None
        is_tooltip = win_type == _WT_TOOLTIP
        is_combo_popup = win_type == _WT_POPUP and (
            widget.metaObject().className() == "QComboBoxPrivateContainer"
            or widget.findChild(QAbstractItemView) is not None
        )
        if not (is_menu or is_dialog or is_tooltip or is_combo_popup):
            return False
        if widget.property(_STYLED_KEY_PROP) == self._key:
            return False
        widget.setProperty(_STYLED_KEY_PROP, self._key)
        widget.setPalette(self._palette)
        if is_menu or is_dialog or is_combo_popup:
            kind = "menu" if is_menu else ("combo" if is_combo_popup else "dialog")
            widget.setStyleSheet(self._resolve_popup_qss(kind))
        return True

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        try:
            etype = event.type()
            if etype == _EV_POLISH:
                if isinstance(watched, QWidget) and watched.property(_STYLED_KEY_PROP) is None:
                    self.style_widget(watched)
            elif etype == _EV_SHOW:
                if isinstance(watched, QWidget) and watched.property(_STYLED_KEY_PROP) != self._key:
                    self.style_widget(watched)
        except RuntimeError:
            return False
        return False


def install_theme_popup_styler(
    app: QApplication, theme: str = "light", *, preset: Optional[str] = None, density: Optional[str] = None,
) -> ThemePopupStyler:
    """Install (or update) the singleton ``ThemePopupStyler`` on ``app``."""
    existing = getattr(app, _POPUP_STYLER_ATTR, None)
    if isinstance(existing, ThemePopupStyler):
        existing.set_appearance(theme, preset=preset, density=density)
        return existing
    styler = ThemePopupStyler(app, theme=theme, preset=preset, density=density)
    setattr(app, _POPUP_STYLER_ATTR, styler)
    return styler


def get_theme_popup_styler(app: Optional[QApplication] = None) -> Optional[ThemePopupStyler]:
    """Return the installed ``ThemePopupStyler`` if present."""
    target = app if app is not None else QApplication.instance()
    if not isinstance(target, QApplication):
        return None
    styler = getattr(target, _POPUP_STYLER_ATTR, None)
    return styler if isinstance(styler, ThemePopupStyler) else None


def sync_app_palette_and_popups(
    app: Optional[QApplication], theme: str, preset: Optional[str] = None, density: Optional[str] = None,
) -> Optional[ThemePopupStyler]:
    """Sync application/tooltip ``QPalette`` and lazy ``ThemePopupStyler``."""
    bump_appearance_epoch()
    target = app if isinstance(app, QApplication) else QApplication.instance()
    if not isinstance(target, QApplication):
        return None
    norm, eff_preset, eff_density = _normalize_appearance_args(theme, preset, density)
    pal_key = (norm, eff_preset)
    if getattr(target, _PALETTE_KEY_ATTR, None) != pal_key:
        pal = build_qpalette(norm, preset=eff_preset)
        target.setPalette(pal)
        QToolTip.setPalette(pal)
        setattr(target, _PALETTE_KEY_ATTR, pal_key)
    return install_theme_popup_styler(target, norm, preset=eff_preset, density=eff_density)


def _apply_widget_qss_if_stale(widget: QWidget, qss: str, appearance_key: object) -> None:
    if appearance_key is None or widget.property(_SCOPED_QSS_KEY_PROP) != appearance_key:
        widget.setStyleSheet(qss)
        widget.setProperty(_SCOPED_QSS_KEY_PROP, appearance_key)


def _extract_appearance_tuple(appearance_key: object) -> tuple[str, str, str]:
    if isinstance(appearance_key, tuple) and len(appearance_key) >= 3:
        return _normalize_appearance_args(
            str(appearance_key[0]),
            None if appearance_key[1] is None else str(appearance_key[1]),
            None if appearance_key[2] is None else str(appearance_key[2]),
        )
    return _normalize_appearance_args("light", None, None)


def _resolve_tabbar_qss(
    theme: str, variant: str, preset: str, density: str, fallback_qss: str
) -> str:
    fn = build_tabbar_stylesheet if callable(build_tabbar_stylesheet) else getattr(
        _theme_mod, "build_tabbar_stylesheet", None
    )
    if callable(fn):
        return fn(theme, variant, preset=preset, density=density)
    return fallback_qss


def _is_inside_card_frame(child: QWidget, root: QWidget) -> bool:
    anc = child.parentWidget()
    while anc is not None:
        if isinstance(anc, QFrame) and bool(anc.property("card")):
            return True
        if anc is root:
            break
        anc = anc.parentWidget()
    return False


def _is_split_stack(stack: QStackedWidget) -> bool:
    cur = stack.currentIndex()
    for i in range(stack.count()):
        if i == cur or (page := stack.widget(i)) is None:
            continue
        if isinstance(page, QTabWidget) or page.findChild(QTabWidget) is not None or len(page.findChildren(QWidget)) >= 25:
            return True
    return False


def _has_split_container(widget: QWidget) -> bool:
    if isinstance(widget, QFrame) and bool(widget.property("card")):
        return False
    for tw in widget.findChildren(QTabWidget):
        if not _is_inside_card_frame(tw, widget):
            return True
    for sw in widget.findChildren(QStackedWidget):
        if sw.objectName() == "qt_tabwidget_stackedwidget" or isinstance(sw.parentWidget(), QTabWidget):
            continue
        if not _is_inside_card_frame(sw, widget) and _is_split_stack(sw):
            return True
    return False


def _set_pending_qss(widget: QWidget, qss: Optional[str], appearance_key: object) -> None:
    setattr(widget, _SCOPED_PENDING_QSS_ATTR, qss)
    setattr(widget, _SCOPED_PENDING_KEY_ATTR, appearance_key)


class _DeferredShowFilter(QObject):
    """Applies deferred scoped QSS as soon as an explicitly hidden widget is shown."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        try:
            if event.type() in (_EV_SHOW, _EV_SHOW_TO_PARENT) and isinstance(watched, QWidget) and not watched.isHidden():
                pending_qss = getattr(watched, _SCOPED_PENDING_QSS_ATTR, None)
                if pending_qss is not None:
                    pending_key = getattr(watched, _SCOPED_PENDING_KEY_ATTR, None)
                    _set_pending_qss(watched, None, None)
                    _apply_scoped_recursive(watched, pending_qss, pending_key, allow_defer=False)
        except RuntimeError:
            return False
        return False


def _defer_until_show(widget: QWidget, qss: str, appearance_key: object) -> None:
    _set_pending_qss(widget, qss, appearance_key)
    if getattr(widget, _SCOPED_SHOW_HOOKED_ATTR, False):
        return
    app = QApplication.instance()
    holder = app if isinstance(app, QApplication) else widget
    flt = getattr(holder, _SHOW_FILTER_ATTR, None)
    if not isinstance(flt, _DeferredShowFilter):
        flt = _DeferredShowFilter(holder)
        setattr(holder, _SHOW_FILTER_ATTR, flt)
    widget.installEventFilter(flt)
    setattr(widget, _SCOPED_SHOW_HOOKED_ATTR, True)


def _hook_container_changed(container: QTabWidget | QStackedWidget) -> None:
    if getattr(container, _SCOPED_STACK_HOOKED_ATTR, False):
        return
    cont_ref = weakref.ref(container)

    def _on_changed(index: int) -> None:
        cont = cont_ref()
        if cont is None:
            return
        page = cont.widget(index)
        pending_qss = getattr(cont, _SCOPED_PENDING_QSS_ATTR, None)
        if page is None or pending_qss is None:
            return
        pending_key = getattr(cont, _SCOPED_PENDING_KEY_ATTR, None)
        _apply_scoped_recursive(page, pending_qss, pending_key, allow_defer=False)

    container.currentChanged.connect(_on_changed)
    setattr(container, _SCOPED_STACK_HOOKED_ATTR, True)


def _apply_scoped_recursive(
    widget: QWidget,
    qss: str,
    appearance_key: object,
    *,
    allow_defer: bool = True,
) -> None:
    if isinstance(widget, QTabWidget):
        if widget.styleSheet():
            widget.setStyleSheet("")
        norm, eff_preset, eff_density = _extract_appearance_tuple(appearance_key)
        variant = (
            "dedup_compact"
            if widget.objectName() == "DedupResultTabs"
            else ("subtabs" if bool(widget.property("subtabs")) else "normal")
        )
        bar = widget.tabBar()
        if bar is not None:
            tab_qss = _resolve_tabbar_qss(norm, variant, eff_preset, eff_density, qss)
            _apply_widget_qss_if_stale(bar, tab_qss, (appearance_key, variant))
        widget.update()
        _set_pending_qss(widget, qss, appearance_key)
        _hook_container_changed(widget)
        current = widget.currentWidget()
        if current is not None:
            _apply_scoped_recursive(current, qss, appearance_key, allow_defer=False)
        return

    if isinstance(widget, QStackedWidget) and _is_split_stack(widget):
        if widget.styleSheet():
            widget.setStyleSheet("")
        _set_pending_qss(widget, qss, appearance_key)
        _hook_container_changed(widget)
        current = widget.currentWidget()
        if current is not None:
            _apply_scoped_recursive(current, qss, appearance_key, allow_defer=False)
        return

    if allow_defer and not widget.isWindow() and widget.isHidden():
        _defer_until_show(widget, qss, appearance_key)
        return

    if _has_split_container(widget):
        if widget.styleSheet():
            widget.setStyleSheet("")
        _set_pending_qss(widget, None, None)
        for child in widget.children():
            if isinstance(child, QWidget) and not isinstance(child, QSplitterHandle):
                _apply_scoped_recursive(child, qss, appearance_key, allow_defer=True)
        return

    _set_pending_qss(widget, None, None)
    _apply_widget_qss_if_stale(widget, qss, appearance_key)


def apply_scoped_view_stylesheet(view: QWidget, qss: str, appearance_key: object) -> None:
    """Apply view QSS recursively, scoping inactive tabs/stacks and hidden panels."""
    _apply_scoped_recursive(view, qss, appearance_key, allow_defer=False)
