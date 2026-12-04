"""Zero-QSS native QPainter widget & surface styling engine (<16ms theme switches)."""

from __future__ import annotations
from functools import lru_cache
from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QIcon, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDialog,
    QFrame, QHeaderView, QLabel, QLineEdit, QListView, QPlainTextEdit, QPushButton,
    QRadioButton, QScrollArea, QScrollBar, QSplitterHandle, QStatusBar, QStyle,
    QStyleOptionButton, QStyleOptionHeader, QStyleOptionToolButton, QStyleOptionViewItem,
    QTabBar, QTextEdit, QToolButton, QWidget,
)
from src.ui.icons import paint_icon
from src.ui.theme import MONO_FONT_FAMILIES, get_active_density, get_active_preset, get_mono_font, get_palette, get_ui_font
from src.ui.theme_qss import _tokens as _qss_tokens

_APPEARANCE_EPOCH = 1
_isa, _rf, _fm = isinstance, QRectF, QFontMetrics
_WA_HOV, _WA_OPQ = Qt.WidgetAttribute.WA_Hover, Qt.WidgetAttribute.WA_OpaquePaintEvent
_PS, _AF, _FW, _IM, _AT = Qt.PenStyle, Qt.AlignmentFlag, QFont.Weight, QIcon.Mode, Qt.ArrowType
_NPEN, _SOL, _DSH, _ELR = _PS.NoPen, _PS.SolidLine, _PS.DashLine, Qt.TextElideMode.ElideRight
_AL, _AHC, _AVC, _AC = int(_AF.AlignLeft), int(_AF.AlignHCenter), int(_AF.AlignVCenter), _AF.AlignCenter
_HM, _VM, _MN = int(_AF.AlignHorizontal_Mask), int(_AF.AlignVertical_Mask), int(Qt.TextFlag.TextShowMnemonic)
_ALV, _ALVM, _ACM = _AL | _AVC, _AL | _AVC | _MN, int(_AC) | _MN
_WN, _WM, _WS, _WB = int(_FW.Normal), int(_FW.Medium), int(_FW.DemiBold), int(_FW.Bold)
_IN, _IA, _ID = _IM.Normal, _IM.Active, _IM.Disabled

_PE, _CE, _CC, _CT, _SC, _PM, _SF = QStyle.PrimitiveElement, QStyle.ControlElement, QStyle.ComplexControl, QStyle.ContentsType, QStyle.SubControl, QStyle.PixelMetric, QStyle.StateFlag
_S0, _EN, _ON, _NC, _OV, _SNK, _FOC, _SEL, _HOR = _SF(0), _SF.State_Enabled, _SF.State_On, _SF.State_NoChange, _SF.State_MouseOver, _SF.State_Sunken, _SF.State_HasFocus, _SF.State_Selected, _SF.State_Horizontal
_BF_MENU, _TBF, _VIF = QStyleOptionButton.ButtonFeature.HasMenu, QStyleOptionToolButton.ToolButtonFeature, QStyleOptionViewItem.ViewItemFeature
_CR, _CG = QPalette.ColorRole, QPalette.ColorGroup
_SIMPLE_HOV = (QPushButton, QToolButton, QComboBox, QCheckBox, QRadioButton, QTabBar, QSplitterHandle, QScrollBar, QHeaderView)
_HOV_CLS = _SIMPLE_HOV + (QAbstractSpinBox, QLineEdit, QPlainTextEdit, QTextEdit)

_BOLD_VARS = frozenset({"primary", "accent", "success", "danger", "danger-outline", "outline"})
_SOLID_BTNS = {"primary": ("cb", "ch", "cp", "ct"), "accent": ("ac", "ah", "ap", "at"), "success": ("sg", "sh", "sp", "_w"), "danger": ("d0", "d1", "d2", "_w")}
_FLAT_BTNS = {"danger-outline": ("db", "dg", "ds", "ds", "dg", "dg", "d_bd"), "danger-ghost": (None, "dg", "ds", "ds", "db", "dg", None), "ghost": (None, "ts", "bh", "bx", None, "tp", None), "outline": ("br", "tp", "bh", "bx", "ts", "tp", "d_bd")}
_COV_COL = {"full": "sc", "high": "ac", "mid": "wr", "low": "dg", "idle": "tm"}
_TONES = {"success": "ssscsb", "warning": "wswrwb", "danger": "dsdgdb", "error": "dsdgdb", "purple": "psprpb", "accent": "asacab", "muted": "batsbd", "neutral": "batsbd"}
_ROLE_F = {"title": (16, _WS), "page-title": (16, _WS), "display": (20, _WB), "section": (13, _WS), "subtitle": (12, None), "muted": (12, None), "micro": (11, _WS)}
_OBJ_F = {"CoveragePercent": (20, _WB), "AppBrandTitle": (14, _WB), "CoverageVerdict": (13, _WS), "WorkspaceSwitcherTitle": (13, _WS), "AppBrandSub": (11, None), "WorkspaceSwitcherSub": (11, None)}
_LBL_PF = (("badge", 11, _WS), ("navBadge", 11, _WS), ("sidebarSection", 11, _WS), ("statValue", 20, _WB), ("coverageStatValue", 14, _WB), ("statTitle", 12, None), ("coverageStatTitle", 11, None))
_TAB_ARR = {_AT.LeftArrow: "chevron-left", _AT.RightArrow: "chevron-right", _AT.UpArrow: "chevron-up", _AT.DownArrow: "chevron-down"}
_SURF_OBJS = frozenset({"Sidebar", "SidebarDivider", "PageHeaderBar", "TopBar", "TablesSourcePanel", "EmptyStateIconWell", "DropZone", "CoverageBanner"})
_SURF_PROPS = ("toolbar", "summaryStrip", "segmented", "statCard", "sourceCard", "card", "actionBar", "coverageStat")
_HP_END = (QStyleOptionHeader.SectionPosition.End, QStyleOptionHeader.SectionPosition.OnlyOneSection)
_PM_SP = (_PM.PM_CheckBoxLabelSpacing, _PM.PM_RadioButtonLabelSpacing)
_PM_Z = (_PM.PM_ButtonShiftHorizontal, _PM.PM_ButtonShiftVertical, _PM.PM_TabBarTabShiftHorizontal, _PM.PM_TabBarTabShiftVertical)

def bump_appearance_epoch() -> int:
    global _APPEARANCE_EPOCH
    _APPEARANCE_EPOCH += 1
    return _APPEARANCE_EPOCH

def get_appearance_epoch() -> int: return _APPEARANCE_EPOCH

def has_qss_ancestor(w) -> bool:
    app = QApplication.instance()
    if _isa(app, QApplication) and app.styleSheet(): return True
    while w is not None:
        if w.styleSheet(): return True
        w = w.parentWidget()
    return False

_qss = has_qss_ancestor
def _bp(w, k): return w is not None and bool(w.property(k))
def _sp(w, k): return str(w.property(k) or "") if w is not None else ""
def _onm(w): return w.objectName() if w is not None else ""
def _isz(sz, d=16): return (sz.width(), sz.height()) if sz.isValid() and sz.width() > 0 else (d, d)
def _tw(f, t): return _fm(f).size(_MN, t).width() if t else 0
def _adef(al, dh): return (al | (0 if al & _HM else dh)) | (0 if al & _VM else _AVC)
def _sm(w): return _bp(w, "compact") or _sp(w, "size") == "sm"
def _hc(w): return _bp(w, "statCard") or _bp(w, "sourceCard")
def _tn(k, d="asacab"):
    s = _TONES.get(k, d)
    return s[:2], s[2:4], s[4:]
def _cmap(theme):
    p = get_active_preset()
    return get_qcolor_map("dark" if theme == "dark" else "light", p), p

@lru_cache(16)
def get_qcolor_map(norm_theme: str, preset: str) -> dict[str, QColor]:
    out = {k: QColor(v) for k, v in get_palette(norm_theme, preset=preset).items()}
    for k, v in _qss_tokens(norm_theme, preset, "comfortable").items():
        if v.startswith("#"): out[k] = QColor(v)
    out["_w"], out["_sdiv"], out["_shov"] = QColor("#FFFFFF"), QColor(128, 128, 128, 90), QColor(128, 128, 128, 42)
    return out

@lru_cache(64)
def _cf(px, wt, mono=False):
    f = (get_mono_font if mono else get_ui_font)(weight=_FW(wt))
    f.setPixelSize(px)
    return f

@lru_cache(64)
def _pal_cached(norm, preset, kind, key=""):
    c, pal = get_qcolor_map(norm, preset), QPalette()
    fg, d, a = c["tp"], c["dt"], c["ba"]
    if kind == "lbl":
        roles, act, dis = (_CR.WindowText, _CR.Text), (c.get(key, fg),) * 2, (d, d)
    else:
        iv = kind == "view"
        bg = c["bs" if iv else key]
        roles = (_CR.Window, _CR.Base, _CR.AlternateBase, _CR.Text, _CR.WindowText, _CR.PlaceholderText, _CR.Highlight, _CR.HighlightedText)
        act = (bg, bg, c["bg" if iv else "ba"], fg, fg, c["tm"], c["bx" if iv else "ac"], fg if iv else c["_w"])
        dis = (a, a, a, d, d, d, a, d)
    for r, av, dv in zip(roles, act, dis):
        for g, col in ((_CG.Active, av), (_CG.Inactive, av), (_CG.Disabled, dv)): pal.setColor(g, r, col)
    return pal

def _spal(w, norm, preset, kind, key=""):
    tk = (_APPEARANCE_EPOCH, norm, preset, kind, key)
    if getattr(w, "_npk", None) != tk:
        w.setPalette(_pal_cached(norm, preset, kind, key))
        w._npk = tk

def _wtheme(w):
    for s in (w.style() if w else None, getattr(QApplication.instance(), "_app_proxy_style", None)):
        if callable(fn := getattr(s, "theme", None)): return "dark" if fn() == "dark" else "light"
    return "light"

def _chev(p, name, r, col, mx=11.5, mn=8.0, sw=1.6):
    av = min(r.width(), r.height())
    s = min(mx, max(mn, av)) if av >= mn else max(4.0, av)
    paint_icon(p, name, _rf(r.center().x() - s * 0.5, r.center().y() - s * 0.5, s, s), col, stroke_width=sw)

def _line(p, x1, y1, x2, y2, col):
    p.setPen(QPen(col, 1))
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

def _edge(p, r, c, bg=None, top=None, right=None, bot=None):
    p.save()
    if bg: p.fillRect(r, c[bg])
    if top: _line(p, r.left(), r.top() + 0.5, r.right(), r.top() + 0.5, c[top])
    if right: _line(p, r.right() - 0.5, r.top(), r.right() - 0.5, r.bottom() - (1 if bot else 0), c[right])
    if bot: _line(p, r.left(), r.bottom() - 0.5, r.right(), r.bottom() - 0.5, c[bot])
    p.restore()

def _ipaint(p, ico, x, cy, iw, ih, md=_IN, chk=False):
    ico.paint(p, QRect(int(round(x)), int(round(cy - ih * 0.5)), iw, ih), _AC, md, QIcon.State.On if chk else QIcon.State.Off)

def _rbox(p, rect, rad, fill, bd=None, bw=1.0, ps=_SOL):
    ins = bw * 0.5 if bd is not None else 0.0
    r = _rf(rect).adjusted(ins, ins, -ins, -ins)
    if r.width() <= 0.5 or r.height() <= 0.5: return
    rd = max(0.0, min(rad - ins, r.width() * 0.5, r.height() * 0.5))
    p.save(); p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(bd, bw, ps) if bd is not None else _NPEN)
    p.setBrush(QBrush(fill) if fill is not None else Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(r, rd, rd); p.restore()

def _dtext(p, r, flags, text, font, col, elide=False):
    if elide: text = "\n".join(_fm(font).elidedText(t, _ELR, max(4, int(r.width()))) for t in text.replace("\u2028", "\n").split("\n"))
    p.save(); p.setFont(font); p.setPen(col); p.drawText(r, flags, text); p.restore()

def _inp_box(c, preset, st, w, efoc=False):
    en, hov = bool(st & _EN), bool(st & _OV) or (w is not None and w.underMouse())
    foc = bool(st & _FOC) or efoc or (w is not None and w.hasFocus())
    return (7 if preset == "fluent" else 6), c["bi" if en else "ba"], c["bl" if not en else ("ac" if foc else ("br" if hov else "bd"))], en, hov

def _lbl_col(w):
    o, r = w.objectName(), _sp(w, "role")
    if o == "CoverageVerdict": return "sc" if _sp(w, "coverageState") == "full" else "tp"
    if o == "CoveragePercent": return _COV_COL.get(_sp(w, "coverageLevel"), "ac")
    if cv := w.property("coverageStatValue"):
        t = str(cv).lower()
        return _tn(t)[1] if t in ("success", "danger", "accent") else "tp"
    if _bp(w, "coverageStatTitle") or _bp(w, "statTitle") or r == "subtitle": return "ts"
    if r in ("muted", "micro") or _bp(w, "sidebarSection") or o in ("AppBrandSub", "WorkspaceSwitcherSub"): return "tm"
    return "tp" if r in ("title", "page-title", "display", "section") or _bp(w, "statValue") or o in ("AppBrandTitle", "WorkspaceSwitcherTitle") else None

def _paint_surface(w) -> bool:
    norm, preset = _wtheme(w), get_active_preset()
    c = get_qcolor_map(norm, preset)
    if _isa(w, QLabel) and not (w.property("badge") or w.property("navBadge")):
        if ck := _lbl_col(w): _spal(w, norm, preset, "lbl", ck)
        return False
    if _isa(w, QStatusBar):
        _spal(w, norm, preset, "lbl", "ts")
        return False
    if _isa(w, QScrollArea) or _bp(w, "toolbar"): return True

    obj, p = w.objectName(), QPainter(w)
    try:
        r = _rf(w.rect())
        if _isa(w, QLabel):
            nb = w.property("navBadge")
            raw = nb or w.property("badge")
            k = ("muted" if nb else "accent") if raw is True else str(raw or "").lower()
            bk, fk, dk = _tn(k) if nb and k in ("warning", "accent") else (("ba", "ts", "bl") if nb else _tn(k))
            _rbox(p, r, min(9 if nb else 10, r.height() * 0.5), c[bk], c[dk])
            if txt := w.text(): _dtext(p, w.contentsRect(), _adef(int(w.alignment()), _AHC), txt, w.font(), c[fk if w.isEnabled() else "dt"], True)
        elif _isa(w, (QPlainTextEdit, QTextEdit)):
            en, drag = w.isEnabled(), _bp(w, "dragActive")
            bk = "as" if drag else ("bi" if en else "ba")
            _spal(w, norm, preset, "edit", bk)
            vp = w.viewport()
            foc, hov = w.hasFocus() or (vp is not None and vp.hasFocus()), w.underMouse() or (vp is not None and vp.underMouse())
            _rbox(p, r, 7 if preset == "fluent" else 6, c[bk], c["ac" if drag else ("bl" if not en else ("ac" if foc else ("br" if hov else "bd")))], 1.5 if drag else 1, _DSH if drag else _SOL)
        elif _isa(w, QAbstractItemView):
            _spal(w, norm, preset, "view")
            _rbox(p, r, 6 if obj == "TablesSourceList" else (8 if _isa(w, QListView) else 2), c["bs"], None if obj == "TablesSourceList" or _bp(w, "borderless") else c["bd"])
        elif obj == "Sidebar": _edge(p, r, c, "bb", right="bd")
        elif ab := w.property("actionBar"):
            d = str(ab) == "danger"
            _edge(p, r, c, "ds" if d else "bs", top="db" if d else "bd")
        elif obj in ("PageHeaderBar", "TopBar"): _edge(p, r, c, "bw" if obj == "PageHeaderBar" else "bs", bot="bd")
        elif obj == "DropZone":
            cp, d = _bp(w, "compact"), _bp(w, "dragActive")
            _rbox(p, r, 8 if cp else 10, c["as" if d else "bs"], c["ac" if d else "br"], 1.5 if d or not cp else 1, _DSH)
        elif obj == "SidebarDivider": p.fillRect(r, c["bd"])
        elif type(w).__name__ == "QTableCornerButton": _edge(p, r, c, "ba", right="bl", bot="bd")
        elif _isa(w, QFrame) and (sh := w.frameShape()) in (QFrame.Shape.HLine, QFrame.Shape.VLine):
            hv = sh == QFrame.Shape.HLine
            m = int(r.center().y() if hv else r.center().x()) + 0.5
            _line(p, r.left() if hv else m, m if hv else r.top(), r.right() if hv else m, m if hv else r.bottom(), c["bl"])
        else:
            if _bp(w, "summaryStrip") or _bp(w, "segmented"): rad, bk, dk = 7, "ba", ("bl" if _bp(w, "summaryStrip") else "bd")
            elif _hc(w) or _bp(w, "card") or obj == "TablesSourcePanel": rad, bk, dk = 8, "bs", ("br" if _hc(w) and w.underMouse() else "bd")
            elif obj == "EmptyStateIconWell":
                d = _bp(w, "dragActive")
                rad, bk, dk = min(r.width(), r.height()) * 0.5, ("as" if d else "ba"), ("ab" if d else "bd")
            elif obj == "CoverageBanner": rad, bk, dk = 8, "bs", ("sb" if _sp(w, "coverageState") == "full" else "bd")
            elif cs := w.property("coverageStat"):
                t = str(cs).lower()
                bk, _, dk = _tn(t) if t in ("success", "danger", "accent") else ("ba", "", "bl")
                rad = 6
            else: return False
            _rbox(p, r, rad, c[bk], c[dk])
    finally:
        p.end()
    return True

class NativeSurfaceFilter(QObject):
    def eventFilter(self, watched, event) -> bool:
        if event.type() != QEvent.Type.Paint or not _isa(watched, QWidget): return False
        try:
            if _qss(watched):
                if getattr(watched, "_npad", False):
                    watched.setContentsMargins(0, 0, 0, 0)
                    watched._npad = False
                return False
            return _paint_surface(watched)
        except RuntimeError:
            return False

_FALLBACK = NativeSurfaceFilter()

def _hook(w):
    app = QApplication.instance()
    flt = getattr(app, "_nsf", None) if app else _FALLBACK
    if app and not _isa(flt, NativeSurfaceFilter): flt = NativeSurfaceFilter(app); app._nsf = flt
    w.removeEventFilter(flt); w.installEventFilter(flt)

def polish_native_widget(w: QWidget, theme: str = "light") -> None:
    zq = not _qss(w)
    norm, preset, nat = ("dark" if theme == "dark" else "light"), get_active_preset(), zq and not _isa(w.window(), QDialog)
    if _isa(w, _HOV_CLS): w.setAttribute(_WA_HOV, True)
    if _isa(w, _SIMPLE_HOV):
        if _isa(w, QPushButton) and w.objectName() == "SwapABButton" and zq: w.setFixedSize(30, 30)
        elif _isa(w, QScrollBar) and zq: w.setAttribute(_WA_OPQ, False)
        elif _isa(w, QHeaderView) and (vp := w.viewport()) is not None: vp.setAttribute(_WA_HOV, True)
        return
    if _isa(w, QAbstractSpinBox):
        if (le := w.lineEdit()) is not None:
            le.setAutoFillBackground(False)
            if nat: le.setTextMargins(4, 0, 2, 0)
        return
    if _isa(w, QLineEdit):
        if _isa(w.parentWidget(), (QAbstractSpinBox, QComboBox)): w.setAutoFillBackground(False); return
        if _bp(w, "mono"): w.setFont(_cf(13, _WS, True))
        if nat:
            w.setTextMargins(6, 1, 6, 1)
            if w.maximumHeight() >= 28 and w.minimumHeight() < 28: w.setMinimumHeight(28)
        return
    obj = w.objectName()
    if _isa(w, QLabel):
        role, b, nb, ssec = _sp(w, "role"), w.property("badge"), w.property("navBadge"), _bp(w, "sidebarSection")
        mono = _bp(w, "mono") or obj == "CoveragePercent"
        px, wt = next(((s, fw) for k, s, fw in _LBL_PF if w.property(k)), _OBJ_F.get(obj, _ROLE_F.get(role, (None, None))))
        if mono or px or wt:
            cf = w.font()
            w.setFont(_cf(px or 13, wt or (_WS if mono else _WN), mono or cf.fixedPitch() or cf.family() in MONO_FONT_FAMILIES))
        if nat:
            if b or nb or ssec: w.setContentsMargins(*((8, 2, 8, 2) if b else ((6, 1, 6, 1) if nb else (8, 8, 8, 3)))); w._npad = True
            elif ck := _lbl_col(w): _spal(w, norm, preset, "lbl", ck)
        if px or role or mono or obj in _OBJ_F: _hook(w)
        return
    if _isa(w, QStatusBar):
        if nat: w.setFont(_cf(12, _WN)); _spal(w, norm, preset, "lbl", "ts")
    elif _isa(w, (QPlainTextEdit, QTextEdit)):
        if _bp(w, "mono"): w.setFont(_cf(13, _WS, True))
        if nat:
            if (doc := w.document()) is not None and doc.documentMargin() < 5: doc.setDocumentMargin(5)
            _spal(w, norm, preset, "edit", "as" if _bp(w, "dragActive") else ("bi" if w.isEnabled() else "ba"))
    elif _isa(w, QScrollArea):
        if nat:
            w.setFrameShape(QFrame.Shape.NoFrame); w.setAutoFillBackground(False)
            if (vp := w.viewport()) is not None: vp.setAutoFillBackground(False)
    elif _isa(w, QAbstractItemView):
        if nat: _spal(w, norm, preset, "view")
    else:
        if obj == "SidebarDivider" and nat: w.setFixedHeight(1)
        if _hc(w): w.setAttribute(_WA_HOV, True)
        if not (_isa(w, QFrame) or obj in _SURF_OBJS or type(w).__name__ == "QTableCornerButton" or any(w.property(k) for k in _SURF_PROPS)): return
    _hook(w)

def _btn_fspec(w, chk):
    if w is None: return 13, _WM
    if _sp(w, "metricPill") == "warning": return 11, _WS
    if _bp(w, "filterPill") or _bp(w, "segment"): return 12, (_WS if _bp(w, "filterPill") or chk else _WM)
    if _bp(w, "nav"): return 13, (_WS if chk else _WM)
    return (12 if _sm(w) else 13), (_WS if _sp(w, "variant").lower() in _BOLD_VARS else _WM)

def _btn_vis(w, preset, en, hov, prs, chk, foc, h):
    o, v = _onm(w), _sp(w, "variant").lower()
    if o in ("WorkspaceSwitcher", "SwapABButton"):
        ws, rad = o == "WorkspaceSwitcher", (8 if o == "WorkspaceSwitcher" else h * 0.5)
        return ("d_bg", "d_bd", "dt", rad) if not en else ("bx" if prs else ("bh" if hov else "bs"), "br" if hov or prs else "bd", "tp" if ws or hov else "ts", rad)
    if _bp(w, "nav") or _bp(w, "segment"):
        nv = _bp(w, "nav")
        rad = 6 if nv else 5
        if not en: return None, None, "dt", rad
        return (("bx" if chk else "bh", None, "tp", rad) if chk or hov else (None, None, "ts", rad)) if nv else (("bs", "bd", "tp", rad) if chk else (None, None, "tp" if hov else "ts", rad))
    if _bp(w, "filterPill"):
        rad, t = min(13, h * 0.5), _sp(w, "pillTone").lower()
        bk, fk, dk = _tn(t) if t in ("danger", "success") else _tn("accent")
        return ("d_bg", "d_bd", "dt", rad) if not en else ((bk, dk, fk, rad) if chk else (("bh", "br", "tp", rad) if hov else ("ba", "bd", "ts", rad)))
    if _sp(w, "metricPill") == "warning": return "ws", ("wr" if hov and en else "wb"), "wr", min(11, h * 0.5)
    rad = 7 if preset == "fluent" else 6
    if v in _FLAT_BTNS:
        rbd, rfg, hbg, pbg, hbd, hfg, dbd = _FLAT_BTNS[v]
        return (None, dbd, "dt", rad) if not en else ((pbg if prs else hbg, hbd, hfg, rad) if prs or hov else (None, rbd, rfg, rad))
    if not en: return "d_bg", "d_bd", "dt", rad
    if v in _SOLID_BTNS:
        b0, bh, bp, fg = _SOLID_BTNS[v]
        bk = bp if prs else (bh if hov else b0)
        return bk, bk, fg, rad
    return ("bx" if prs or chk else "bh", "br", "tp", rad) if prs or chk or hov else ("bs", "ac" if foc else "bd", "tp", rad)

def _btn_body(p, r, ico, isz, txt, font, fg, en, hov, chk, nav, ionly, marr):
    hi, (iw, ih) = not ico.isNull(), _isz(isz)
    md, cr = (_ID if not en else (_IN if nav else (_IA if hov else _IN))), _rf(r)
    if marr and not ionly:
        _chev(p, "chevron-down", _rf(cr.right() - 18, cr.top(), 14, cr.height()), fg, 10.5)
        cr.setRight(cr.right() - 16)
    cy = cr.center().y()
    if ionly or (hi and not txt):
        if hi: _ipaint(p, ico, cr.center().x() - iw * 0.5, cy, iw, ih, md, chk)
        return
    x = cr.left() + 10 if nav else max(cr.left() + 4, cr.center().x() - ((iw if hi else 0) + (6 if hi and txt else 0) + _tw(font, txt)) * 0.5)
    if hi:
        _ipaint(p, ico, x, cy, iw, ih, md, chk)
        x += iw + (8 if nav else 6)
    if txt: _dtext(p, _rf(x, cr.top(), max(0, cr.right() - x - (6 if nav else 2)), cr.height()), _ALVM, txt, font, fg)

def _paint_btn(p, w, opt, c, preset, split=False, hm=False, ionly=False):
    st = opt.state
    en, hov, prs, chk, foc = (bool(st & f) for f in (_EN, _OV, _SNK, _ON, _FOC))
    m_hov = split and bool(opt.activeSubControls & _SC.SC_ToolButtonMenu)
    rf = _rf(opt.rect)
    bk, dk, fk, rad = _btn_vis(w, preset, en, hov, prs and not m_hov, chk, foc, rf.height())
    if bk or dk: _rbox(p, rf, rad, c[bk] if bk else None, c[dk] if dk else None)
    fg, fnt = c[fk], _cf(*_btn_fspec(w, chk))
    if split:
        solid = _sp(w, "variant").lower() in _SOLID_BTNS
        mr, br = _rf(rf.right() - 22, rf.top(), 22, rf.height()), _rf(rf.left(), rf.top(), max(0, rf.width() - 22), rf.height())
        if en and m_hov and (hov or prs): _rbox(p, mr.adjusted(1, 1, -1, -1), max(0, rad - 1), c["_shov" if solid else "bh"])
        _line(p, mr.left() + 0.5, rf.top() + 1.5, mr.left() + 0.5, rf.bottom() - 1.5, c["_sdiv" if solid else "bd"])
        _chev(p, "chevron-down", mr, fg, 10.5)
        _btn_body(p, br, opt.icon, opt.iconSize, opt.text, fnt, fg, en, hov, chk, False, ionly, False)
    else:
        _btn_body(p, rf, opt.icon, opt.iconSize, opt.text, fnt, fg, en, hov, chk, _bp(w, "nav"), ionly, hm and not ionly)

def draw_native_primitive(style, el, opt, p, w, theme) -> bool:
    if _qss(w): return False
    c, preset = _cmap(theme)
    if el == _PE.PE_PanelLineEdit:
        if w is None or not _isa(w.parentWidget(), (QAbstractSpinBox, QComboBox)):
            rad, fill, bd, *_ = _inp_box(c, preset, opt.state, w)
            _rbox(p, opt.rect, rad, fill, bd)
        return True
    if el == _PE.PE_PanelStatusBar: _edge(p, _rf(opt.rect), c, "bw", top="bd"); return True
    if el == _PE.PE_FrameTabBarBase: _edge(p, _rf(opt.rect), c, bot="bd"); return True
    return el == _PE.PE_FrameStatusBarItem

def _tab_spec(w):
    if w is not None:
        par = w.parentWidget()
        if w.objectName() == "DedupResultTabs" or _onm(par) == "DedupResultTabs": return 5, 4, 11, 1
        if _bp(w, "subtabs") or _bp(par, "subtabs"): return 12, 5, 12, 2
    return 14, 7, 13, 2

def draw_native_control(style, el, opt, p, w, theme) -> bool:
    if _qss(w): return False
    c, preset = _cmap(theme); st = opt.state
    if el == _CE.CE_PushButton:
        _paint_btn(p, w, opt, c, preset, False, bool(opt.features & _BF_MENU) or (_isa(w, QPushButton) and w.menu() is not None), _bp(w, "iconOnly"))
        return True
    if el == _CE.CE_ComboBoxLabel:
        if not opt.editable:
            en, rf = bool(st & _EN), _rf(opt.rect); x = rf.left() + 10
            if not opt.currentIcon.isNull():
                iw, ih = _isz(opt.iconSize); _ipaint(p, opt.currentIcon, x, rf.center().y(), iw, ih, _IN if en else _ID); x += iw + 6
            if opt.currentText: _dtext(p, _rf(x, rf.top(), max(8, rf.right() - 26 - x), rf.height()), _ALV, opt.currentText, w.font() if w else _cf(13, _WN), c["tp" if en else "dt"], True)
        return True
    if el == _CE.CE_TabBarTab:
        _, _, fsz, mr = _tab_spec(w); sel, hov, en = bool(st & _SEL), bool(st & _OV), bool(st & _EN)
        rf = _rf(opt.rect).adjusted(0, 0, -mr, 0)
        if hov and not sel and en: p.save(); p.setClipRect(rf); _rbox(p, rf.adjusted(0, 1, 0, 6), 6, c["bh"]); p.restore()
        if sel: p.fillRect(_rf(rf.left(), rf.bottom() - 2, rf.width(), 2), c["ac"])
        _dtext(p, rf.adjusted(2, 0, -2, -1), _ACM, opt.text, _cf(fsz, _WS if sel else _WM), c["dt" if not en else ("tp" if sel or hov else "ts")])
        return True
    if el in (_CE.CE_HeaderSection, _CE.CE_HeaderEmptyArea):
        ih = el == _CE.CE_HeaderSection
        _edge(p, _rf(opt.rect), c, "bh" if ih and st & _OV and st & _EN else "ba", right="bl" if ih and opt.position not in _HP_END else None, bot="bd")
        return True
    if el == _CE.CE_HeaderLabel:
        if opt.text and (r := _rf(opt.rect).adjusted(6, 0, -4, -1)).width() > 2:
            _dtext(p, r, _adef(int(opt.textAlignment), _AL), opt.text, _cf(12, _WS), c["dt" if not (st & _EN) else ("tp" if st & _OV else "ts")], True)
        return True
    if el == _CE.CE_ItemViewItem and _isa(w, QListView):
        en, sel, hov = bool(st & _EN), bool(st & _SEL), bool(st & _OV)
        if sel or (hov and en): _rbox(p, _rf(opt.rect).adjusted(1, 1, -1, -1), 6, c["bx" if sel else "bh"], c["br"] if sel and w.objectName() == "TablesSourceList" else None)
        x, cy, ft = opt.rect.left() + 8, opt.rect.center().y(), opt.features
        if ft & _VIF.HasCheckIndicator:
            co = QStyleOptionViewItem(opt); co.rect = QRect(int(round(x)), int(round(cy - 8)), 16, 16)
            co.state = (_EN if en else _S0) | (_ON if opt.checkState == Qt.CheckState.Checked else (_NC if opt.checkState == Qt.CheckState.PartiallyChecked else _S0)) | (_OV if hov else _S0)
            style.drawPrimitive(_PE.PE_IndicatorItemViewItemCheck, co, p, w); x += 22
        if ft & _VIF.HasDecoration and not opt.icon.isNull():
            dw, dh = _isz(opt.decorationSize); _ipaint(p, opt.icon, x, cy, dw, dh, _IN if en else _ID); x += dw + 6
        if opt.text:
            bf = QFont(opt.font); fg = c["tp" if en else "dt"]
            if sel: bf.setWeight(_FW.DemiBold)
            elif opt.index.isValid() and (fd := opt.index.data(Qt.ItemDataRole.ForegroundRole)) is not None:
                col = fd.color() if _isa(fd, QBrush) else (fd if _isa(fd, QColor) else None)
                if col is not None and col.isValid(): fg = col
            ln, r = opt.text.replace("\u2028", "\n").split("\n"), _rf(x, opt.rect.top(), max(4, opt.rect.right() - 8 - x), opt.rect.height())
            if len(ln) > 1:
                f2 = _cf(11, _WN); h1, h2 = _fm(bf).height(), _fm(f2).height(); y0 = r.center().y() - (h1 + h2 + 2) / 2
                _dtext(p, _rf(r.left(), y0, r.width(), h1), _ALV, ln[0], bf, fg, True); _dtext(p, _rf(r.left(), y0 + h1 + 2, r.width(), h2), _ALV, " ".join(ln[1:]), f2, c["ts" if en else "dt"], True)
            else: _dtext(p, r, _ALV, opt.text, bf, fg, True)
        return True
    if el == _CE.CE_ProgressBar:
        rf, mn, mx, val = _rf(opt.rect), opt.minimum, opt.maximum, opt.progress
        cov = _onm(w) == "CoverageBar"; lvl = _sp(w, "coverageLevel") if cov else ""
        _rbox(p, rf, min(4 if cov else 5, rf.height() * 0.5), c["ba"], None if cov else c["bd"])
        inn = rf if cov else rf.adjusted(1, 1, -1, -1)
        if inn.width() > 2 and inn.height() > 1 and lvl != "idle":
            cw = max(12, inn.width() * 0.35) if not cov and mn == 0 and mx == 0 else (max(6 if cov else 4, inn.width() * min(1.0, (val - mn) / (mx - mn))) if mx > mn and val > mn else 0)
            if cw > 0: _rbox(p, _rf(inn.left(), inn.top(), min(inn.width(), cw), inn.height()), min(4, inn.height() * 0.5), c[_COV_COL.get(lvl, "ac") if cov else "ac"])
        if not cov and opt.textVisible and opt.text and rf.height() >= 12: _dtext(p, rf, int(_AC), opt.text, _cf(11, _WS), c["tp"])
        return True
    return False

def draw_native_complex_control(style, cc, opt, p, w, theme) -> bool:
    if _qss(w): return False
    c, preset = _cmap(theme); st = opt.state
    if cc == _CC.CC_ToolButton:
        par = w.parentWidget() if w else None
        if _isa(par, QLineEdit):
            if not opt.icon.isNull(): iw, ih = _isz(opt.iconSize, 15); _ipaint(p, opt.icon, opt.rect.center().x() - iw * 0.5, opt.rect.center().y(), iw, ih, _IN if st & _EN else _ID)
            return True
        if _isa(par, QTabBar):
            en, hov, rf = bool(st & _EN), bool(st & _OV), _rf(opt.rect).adjusted(1.5, 1.5, -1.5, -1.5)
            _rbox(p, rf, 5, c["bh" if hov and en else "bs"], c["br" if hov and en else "bd"])
            _chev(p, _TAB_ARR.get(opt.arrowType, "chevron-right"), rf, c["tm" if not en else ("tp" if hov else "ts")], 10.5, 7); return True
        _paint_btn(p, w, opt, c, preset, bool(opt.features & _TBF.MenuButtonPopup), bool(opt.features & (_TBF.HasMenu | _TBF.MenuButtonPopup)), _bp(w, "iconOnly") or opt.toolButtonStyle == Qt.ToolButtonStyle.ToolButtonIconOnly)
        return True
    if cc == _CC.CC_ComboBox:
        rad, fill, bd, en, hov = _inp_box(c, preset, st, w, bool(st & _ON)); rf = _rf(opt.rect); _rbox(p, rf, rad, fill, bd)
        _chev(p, "chevron-down", _rf(rf.right() - 24, rf.top(), 22, rf.height()), c["tm" if not en else ("tp" if hov else "ts")], 11.5); return True
    if cc == _CC.CC_SpinBox:
        le = w.lineEdit() if _isa(w, QAbstractSpinBox) else None
        rad, fill, bd, en, hov = _inp_box(c, preset, st, w, le is not None and le.hasFocus())
        rf = _rf(opt.rect); _rbox(p, rf, rad, fill, bd); lx, my, se = rf.right() - 18, rf.center().y(), QAbstractSpinBox.StepEnabledFlag
        p.save()
        for i, nm, sc, flg in ((0, "chevron-up", _SC.SC_SpinBoxUp, se.StepUpEnabled), (1, "chevron-down", _SC.SC_SpinBoxDown, se.StepDownEnabled)):
            rb = _rf(lx, my if i else rf.top() + 1, 17, (rf.bottom() - my if i else my - rf.top()) - 1)
            b_en = en and bool(opt.stepEnabled & flg); b_hv = b_en and hov and bool(opt.activeSubControls & sc)
            if b_hv: _rbox(p, rb.adjusted(1, 0.5, -0.5, -0.5), 3, c["bh"])
            _chev(p, nm, rb, c["tp" if b_hv else ("ts" if b_en else "tm")], 9, 7, 1.55)
        _line(p, lx + 0.5, rf.top() + 1.5, lx + 0.5, rf.bottom() - 1.5, c["bl"]); _line(p, lx + 0.5, my, rf.right() - 1.5, my, c["bl"]); p.restore()
        return True
    if cc == _CC.CC_GroupBox:
        _rbox(p, _rf(opt.rect).adjusted(0, 9 if opt.text else 0, 0, 0), 8, c["bs"], c["bd"])
        if opt.text:
            f = _cf(12, _WS); br = _rf(opt.rect.left() + 10, 0, _tw(f, opt.text) + 12, 18)
            p.fillRect(br, c["bs"]); _dtext(p, br, _ACM, opt.text, f, c["ts" if st & _EN else "dt"])
        return True
    if cc == _CC.CC_ScrollBar:
        if opt.maximum > opt.minimum:
            sr = style.subControlRect(_CC.CC_ScrollBar, opt, _SC.SC_ScrollBarSlider, w)
            if sr.isValid() and sr.width() > 0 and sr.height() > 0:
                act = bool(st & (_OV | _SNK)); m = 1 if act else 2
                pill = _rf(sr).adjusted(0, m, 0, -m) if st & _HOR else _rf(sr).adjusted(m, 0, -m, 0)
                _rbox(p, pill, min(pill.width(), pill.height()) * 0.5, QColor(c["sv" if act else "sr"]))
        return True
    return False

def native_size_from_contents(style, ct, opt, csz, w, theme):
    if _qss(w): return None
    if ct in (_CT.CT_PushButton, _CT.CT_ToolButton):
        if w is not None and _isa(w.parentWidget(), (QLineEdit, QTabBar)): return None
        obj = _onm(w)
        if obj == "SwapABButton": return QSize(30, 30)
        if obj == "WorkspaceSwitcher": return QSize(max(csz.width(), 160), 48)
        txt, ico, isz, ft = opt.text, opt.icon, opt.iconSize, opt.features
        hi, (iw, ih) = not ico.isNull(), _isz(isz)
        split = ct == _CT.CT_ToolButton and bool(ft & _TBF.MenuButtonPopup)
        hm = bool(ft & _TBF.HasMenu) if ct == _CT.CT_ToolButton else (bool(ft & _BF_MENU) or (_isa(w, QPushButton) and w.menu() is not None))
        if _bp(w, "iconOnly") or (hi and not txt): return QSize(max(28, iw + 12) + (22 if split else 0), max(28, ih + 10))
        f, nav = _cf(*_btn_fspec(w, True)), _bp(w, "nav")
        px_p, mh, py_p = (24, 34, 12) if nav else ((20, 26, 6) if _bp(w, "segment") else ((22, 26, 6) if _bp(w, "filterPill") else ((18, 24, 4) if _sp(w, "metricPill") == "warning" else ((18, 26, 8) if _sm(w) else (24, 30, 12)))))
        return QSize(_tw(f, txt) + ((iw + (8 if nav else 6)) if hi else 0) + px_p + (24 if split else (16 if hm else 0)), max(mh, _fm(f).height() + py_p))
    if ct in (_CT.CT_ComboBox, _CT.CT_SpinBox): return QSize(csz.width() + (38 if ct == _CT.CT_ComboBox else 12), max(30, csz.height() + 6))
    if ct == _CT.CT_TabBarTab:
        hp, vp, fsz, mr = _tab_spec(w); f = _cf(fsz, _WS)
        return QSize(_tw(f, opt.text) + ((opt.iconSize.width() + 6) if not opt.icon.isNull() else 0) + hp * 2 + mr, max(csz.height(), _fm(f).height() + vp * 2 + 2))
    if ct == _CT.CT_HeaderSection and opt.orientation == Qt.Orientation.Horizontal:
        cp = get_active_density() == "compact"; vp, fm = (4 if cp else 6), _fm(_cf(12, _WS))
        return QSize(max(csz.width(), fm.horizontalAdvance(opt.text) + 20 + (16 if opt.sortIndicator != QStyleOptionHeader.SortIndicator.None_ else 0)), max(26 if cp else 30, fm.height() + vp * 2 + 2))
    if ct == _CT.CT_ItemViewItem and _isa(w, QListView):
        cp = get_active_density() == "compact"
        return QSize(csz.width() + 16, max(26 if cp else 30, csz.height() + (4 if cp else 8), 42 if "\u2028" in opt.text or "\n" in opt.text else 0))
    return None

def native_sub_control_rect(style, cc, opt, sc, w):
    if _qss(w): return None
    r = opt.rect
    if cc == _CC.CC_ToolButton and opt.features & _TBF.MenuButtonPopup:
        mw = min(22, r.width())
        return QRect(r.right() - mw + 1, r.top(), mw, r.height()) if sc == _SC.SC_ToolButtonMenu else (QRect(r.left(), r.top(), max(0, r.width() - mw), r.height()) if sc == _SC.SC_ToolButton else None)
    if cc == _CC.CC_GroupBox:
        ht = bool(opt.text)
        return {_SC.SC_GroupBoxFrame: r.adjusted(0, 9 if ht else 0, 0, 0), _SC.SC_GroupBoxContents: r.adjusted(12, 22 if ht else 10, -12, -10), _SC.SC_GroupBoxLabel: QRect(r.left() + 14, r.top(), max(20, r.width() - 28), 18)}.get(sc)
    return QRect() if cc == _CC.CC_ScrollBar and sc in (_SC.SC_ScrollBarSubLine, _SC.SC_ScrollBarAddLine) else None

def native_pixel_metric(metric, opt, w):
    if metric in _PM_SP: return 7
    if metric in _PM_Z: return 0
    if _qss(w): return None
    if metric == _PM.PM_ScrollBarExtent: return 10
    if metric == _PM.PM_DefaultFrameWidth and w is not None:
        return 3 if _isa(w, (QPlainTextEdit, QTextEdit)) else ((2 if w.objectName() == "TablesSourceList" else 4) if _isa(w, QListView) else None)
    return None
