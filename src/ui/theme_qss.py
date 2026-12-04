"""Modular Qt6 QSS builders and scoped stylesheet slices."""

from __future__ import annotations

from functools import lru_cache
import re
from typing import Optional

_VALID_VIEWS = frozenset({"library", "import", "tables", "compare", "duplicates", "settings", "all"})
_VALID_POPUP_KINDS = frozenset({"dialog", "menu", "combo"})
_VALID_TABBAR_VARIANTS = frozenset({"normal", "subtabs", "dedup_compact"})

_INPUT_WIDGETS = {"line": "QLineEdit", "plain": "QPlainTextEdit", "text": "QTextEdit", "spin": "QSpinBox", "combo": "QComboBox"}
_TOK_RE = re.compile(r"@([a-z0-9_]+)")


def _theme_mod():
    from src.ui import theme as _theme

    return _theme


def _normalize_args(
    theme: str = "light", preset: Optional[str] = None, density: Optional[str] = None,
) -> tuple[str, str, str]:
    t = _theme_mod()
    return ("dark" if theme == "dark" else "light", t._normalize_preset(preset), t._normalize_density(density))


def _tokens(norm_theme: str, eff_preset: str, eff_density: str) -> dict[str, str]:
    t = _theme_mod()
    p = t.get_palette(norm_theme, preset=eff_preset)
    return {
        "ui": t.UI_FONT_CSS,
        "mn": t.MONO_FONT_CSS,
        "ip": "2px 8px" if eff_density == "compact" else "4px 8px",
        "hp": "4px 10px" if eff_density == "compact" else "6px 10px",
        "cr": "7px" if eff_preset == "fluent" else "6px",
        "bc": "background-color",
        "b1": "border:1px solid",
        "fw": "font-weight:600",
        "bw": p["bg_window"], "bs": p["bg_surface"], "ba": p["bg_surface_alt"],
        "bi": p["bg_input"], "bh": p["bg_hover"], "bx": p["bg_selected"],
        "bb": p["bg_sidebar"], "bg": p["bg_group_band"],
        "bd": p["border_default"], "br": p["border_strong"], "bl": p["border_subtle"],
        "tp": p["text_primary"], "ts": p["text_secondary"], "tm": p["text_muted"],
        "cb": p["cta_bg"], "ct": p["cta_text"], "ch": p["cta_hover"], "cp": p["cta_pressed"],
        "ac": p["accent"], "ah": p["accent_hover"], "ap": p["accent_pressed"],
        "as": p["accent_soft"], "ab": p["accent_border"], "at": p["accent_text"],
        "sc": p["success"], "ss": p["success_soft"], "sb": p["success_border"],
        "sg": p["success_cta_bg"], "sh": p["success_cta_hover"], "sp": p["success_cta_pressed"],
        "wr": p["warning"], "ws": p["warning_soft"], "wb": p["warning_border"],
        "dg": p["danger"], "ds": p["danger_soft"], "db": p["danger_border"],
        "d0": p["danger_cta_bg"], "d1": p["danger_cta_hover"], "d2": p["danger_cta_pressed"],
        "pr": p["purple"], "ps": p["purple_soft"], "pb": p["purple_border"],
        "dt": p["btn_disabled_text"], "d_bg": p["btn_disabled_bg"], "d_bd": p["btn_disabled_border"],
        "sr": p["scrollbar_rest"], "sv": p["scrollbar_hover"],
    }


def _render(tmpl: str, tok: dict[str, str]) -> str:
    return _TOK_RE.sub(lambda m: tok[m.group(1)], tmpl)


def _build_inputs_css(
    tok: dict[str, str], kinds_csv: str, *, include_combo_popup: bool = False
) -> str:
    kinds = [k.strip() for k in kinds_csv.split(",") if k.strip()]
    sels = [_INPUT_WIDGETS[k] for k in kinds if k in _INPUT_WIDGETS]
    if not sels:
        return ""
    base = ", ".join(sels)
    hov = ", ".join(f"{s}:hover" for s in sels)
    foc = ", ".join(f"{s}:focus" for s in sels)
    dis = ", ".join(f"{s}:disabled" for s in sels)
    parts = [f"{base}{{@bc:@bi;color:@tp;@b1 @bd;border-radius:@cr;padding: 4px 10px;selection-background-color:@ac;selection-color:#FFFFFF;}}"]
    if "line" in kinds:
        parts.append(
            "QLineEdit{padding: 3px 10px;min-height:24px;}\n"
            "QLineEdit QToolButton{@bc:transparent;border:none;border-radius:0px;padding:0px;margin:0px;min-height:0px;min-width:0px;}\n"
            "QLineEdit QToolButton:hover{@bc:transparent;border:none;}"
        )
    if "combo" in kinds:
        parts.append("QComboBox{min-height:22px;padding-right:20px;}")
    if "spin" in kinds:
        parts.append("QSpinBox{min-height:22px;padding: 3px 4px 3px 8px;}\nQSpinBox QLineEdit{border:none;background:transparent;padding: 0px 4px 0px 2px;margin:0px;min-height:0px;}")
    parts.extend([f"{hov}{{border-color:@br;}}", f"{foc}{{@b1 @ac;}}", f"{dis}{{@bc:@ba;color:@dt;border-color:@bl;}}"])
    if include_combo_popup and "combo" in kinds:
        parts.append("QComboBox QAbstractItemView{@bc:@bs;color:@tp;@b1 @bd;border-radius:6px;padding:3px;selection-background-color:@bx;selection-color:@tp;outline:none;}")
    return _render("\n".join(parts), tok)


def _btn_sel(variant: str, state: str = "") -> str:
    sfx = f":{state}" if state else ""
    return f'QPushButton[variant="{variant}"]{sfx},QToolButton[variant="{variant}"]{sfx}'


def _build_btn_variant_css(tok: dict[str, str], variant: str) -> str:
    solid = {
        "primary": ("@cb", "@ct", "@ch", "@cp"),
        "accent": ("@ac", "@at", "@ah", "@ap"),
        "success": ("@sg", "#FFFFFF", "@sh", "@sp"),
        "danger": ("@d0", "#FFFFFF", "@d1", "@d2"),
    }
    if variant in solid:
        bg, fg, hv, pr = solid[variant]
        lines = [
            f"{_btn_sel(variant)}{{@bc:{bg};color:{fg};@b1 {bg};@fw;}}",
            f"{_btn_sel(variant, 'hover')}{{@bc:{hv};border-color:{hv};}}",
            f"{_btn_sel(variant, 'pressed')}{{@bc:{pr};border-color:{pr};}}",
        ]
        if variant == "primary":
            lines.append('QToolButton[variant="primary"]::menu-button{border-left:1px solid rgba(128,128,128,0.35);}\nQToolButton[variant="primary"]::menu-button:hover{@bc:rgba(128,128,128,0.16);}')
        lines.append(f"{_btn_sel(variant, 'disabled')}{{@bc:@d_bg;border-color:@d_bd;color:@dt;}}")
        return _render("\n".join(lines), tok)
    flat = {
        "danger-outline": ("@dg", "@db", "@fw;", "@ds", "@dg", True),
        "danger-ghost": ("@dg", "transparent", "", "@ds", "@db", False),
        "ghost": ("@ts", "transparent", "", "@bh", "transparent", True),
        "outline": ("@tp", "@br", "@fw;", "@bh", "@ts", True),
    }
    if variant not in flat:
        return ""
    fg, bd, fw, hbg, hbd, has_dis = flat[variant]
    lines = [
        f"{_btn_sel(variant)}{{@bc:transparent;color:{fg};@b1 {bd};{fw}}}",
        f"{_btn_sel(variant, 'hover')}{{@bc:{hbg};{'color:@tp;' if variant == 'ghost' else ''}border-color:{hbd};}}",
    ]
    if has_dis:
        dis_bd = "transparent" if variant == "ghost" else "@d_bd"
        lines.append(f"{_btn_sel(variant, 'disabled')}{{@bc:transparent;border-color:{dis_bd};color:@dt;}}")
    return _render("\n".join(lines), tok)


def _build_tabbar_css(tok: dict[str, str], variant: str) -> str:
    specs = {"subtabs": ("5px 12px", "12px", "2px"), "dedup_compact": ("4px 5px", "11px", "1px")}
    pad, fsize, mright = specs.get(variant, ("7px 14px", "13px", "2px"))
    return _render(
        f"QTabBar::tab{{@bc:transparent;color:@ts;padding: {pad};border:none;border-bottom:2px solid transparent;font-size: {fsize};font-weight:500;margin-right: {mright};}}\n"
        "QTabBar::tab:hover{color:@tp;@bc:@bh;border-top-left-radius:6px;border-top-right-radius:6px;}\n"
        "QTabBar::tab:selected{color:@tp;border-bottom:2px solid @ac;@fw;}\n"
        "QTabBar QToolButton{@bc:@bs;color:@ts;@b1 @bd;border-radius:5px;margin:2px;padding:2px;}\n"
        "QTabBar QToolButton:hover{@bc:@bh;color:@tp;border-color:@br;}",
        tok,
    )


def _build_badges_css(tok: dict[str, str]) -> str:
    tones = (
        ('QLabel[badge="true"],QLabel[badge="accent"],QLabel[badge="primary"],QLabel[badge="info"]', "@as", "@ac", "@ab"),
        ('QLabel[badge="success"]', "@ss", "@sc", "@sb"),
        ('QLabel[badge="warning"]', "@ws", "@wr", "@wb"),
        ('QLabel[badge="danger"]', "@ds", "@dg", "@db"),
        ('QLabel[badge="purple"]', "@ps", "@pr", "@pb"),
        ('QLabel[badge="muted"],QLabel[badge="neutral"]', "@ba", "@ts", "@bd"),
    )
    lines = [f"{','.join(s for s, *_ in tones)}{{border-radius:10px;padding: 2px 8px;font-size:11px;@fw;}}"]
    lines.extend(f"{sel}{{@bc:{bg};color:{fg};@b1 {bd};}}" for sel, bg, fg, bd in tones)
    return _render("\n".join(lines), tok)


def _build_compare_ab_css(tok: dict[str, str]) -> str:
    lines = [
        'QFrame[sourceCard="true"]{@bc:@bs;@b1 @bd;border-radius:8px;}',
        'QFrame[sourceCard="true"]:hover{border-color:@br;}',
        'QPlainTextEdit[dragActive="true"]{@bc:@as;border:1.5px dashed @ac;}',
        "QPushButton#SwapABButton{@bc:@bs;color:@ts;@b1 @bd;border-radius:15px;padding:4px;min-width:30px;max-width:30px;min-height:30px;max-height:30px;}",
        "QPushButton#SwapABButton:hover{@bc:@bh;color:@tp;border-color:@br;}",
        "QFrame#CoverageBanner{@bc:@bs;@b1 @bd;border-radius:8px;}",
        'QFrame#CoverageBanner[coverageState="full"]{@b1 @sb;}',
        "QLabel#CoverageVerdict{font-size:13px;@fw;color:@tp;}",
        'QLabel#CoverageVerdict[coverageState="full"]{color:@sc;}',
        "QLabel#CoveragePercent{font-size:20px;font-weight:700;font-family:@mn;color:@ac;}",
        "QProgressBar#CoverageBar{@bc:@ba;border:none;border-radius:4px;min-height:8px;max-height:8px;text-align:center;color:transparent;}",
        "QProgressBar#CoverageBar::chunk{@bc:@ac;border-radius:4px;}",
    ]
    for lvl, col in (("full", "@sc"), ("high", "@ac"), ("mid", "@wr"), ("low", "@dg"), ("idle", "@tm")):
        lines.append(f'QLabel#CoveragePercent[coverageLevel="{lvl}"]{{color:{col};}}')
        if lvl != "idle":
            lines.append(f'QProgressBar#CoverageBar[coverageLevel="{lvl}"]::chunk{{@bc:{col};}}')
    lines.append('QFrame[coverageStat="true"],QFrame[coverageStat="success"],QFrame[coverageStat="danger"],QFrame[coverageStat="accent"]{border-radius:6px;}')
    lines.append('QLabel[coverageStatTitle="true"]{font-size:11px;color:@ts;}')
    lines.append('QLabel[coverageStatValue="true"],QLabel[coverageStatValue="success"],QLabel[coverageStatValue="danger"],QLabel[coverageStatValue="accent"]{font-size:14px;font-weight:700;}')
    for tone, bg, fg, bd in (("true", "@ba", "@tp", "@bl"), ("success", "@ss", "@sc", "@sb"), ("danger", "@ds", "@dg", "@db"), ("accent", "@as", "@ac", "@ab")):
        lines.append(f'QFrame[coverageStat="{tone}"]{{@bc:{bg};@b1 {bd};}}')
        lines.append(f'QLabel[coverageStatValue="{tone}"]{{color:{fg};}}')
    return _render("\n".join(lines), tok)


def _build_scrollbars_css(tok: dict[str, str]) -> str:
    lines = ["QScrollArea,QScrollArea>QWidget>QWidget{background:transparent;border:none;}", "QAbstractScrollArea::corner{background:transparent;border:none;}"]
    for ori, dim, min_dim, m1, m2 in (("vertical", "width", "min-height", "0px 2px", "0px 1px"), ("horizontal", "height", "min-width", "2px 0px", "1px 0px")):
        opp = "height" if ori == "vertical" else "width"
        lines.extend([
            f"QScrollBar:{ori}{{background:transparent;{dim}:10px;margin:2px;}}",
            f"QScrollBar::handle:{ori}{{background:@sr;{min_dim}:28px;border-radius:3px;margin:{m1};}}",
            f"QScrollBar::handle:{ori}:hover{{background:@sv;margin:{m2};border-radius:4px;}}",
            f"QScrollBar::add-line:{ori},QScrollBar::sub-line:{ori},QScrollBar::add-page:{ori},QScrollBar::sub-page:{ori}{{background:transparent;{opp}:0px;}}",
        ])
    return _render("\n".join(lines), tok)


_SECTION_TEMPLATES: dict[str, str] = {
    "global_window": "QMainWindow,QDialog{@bc:@bw;color:@tp;font-family:@ui;font-size:13px;}",
    "dialog_window": "QDialog{@bc:@bw;color:@tp;font-family:@ui;font-size:13px;}",
    "base": (
        "QLabel{background:transparent;}\n"
        'QLabel[role="title"],QLabel[role="page-title"]{font-size:16px;@fw;color:@tp;}\n'
        'QLabel[role="section"]{font-size:13px;@fw;color:@tp;}\n'
        'QLabel[role="subtitle"]{font-size:12px;color:@ts;}\nQLabel[role="muted"]{font-size:12px;color:@tm;}'
    ),
    "base_extra": 'QLabel[role="display"]{font-size:20px;font-weight:700;color:@tp;}\nQLabel[role="micro"]{font-size:11px;@fw;color:@tm;}',
    "mono": 'QLabel[mono="true"],QLineEdit[mono="true"],QPlainTextEdit[mono="true"]{font-family:@mn;}',
    "metric_pill": 'QPushButton[metricPill="warning"]{@bc:@ws;color:@wr;@b1 @wb;border-radius:11px;padding: 2px 9px;font-size:11px;@fw;min-height:18px;}\nQPushButton[metricPill="warning"]:hover{border-color:@wr;}',
    "divider": "QFrame#SidebarDivider{@bc:@bd;max-height:1px;min-height:1px;}",
    "sidebar_base": "QLabel{background:transparent;}",
    "sidebar_badge_muted": 'QLabel[badge="muted"]{border-radius:10px;padding: 2px 8px;font-size:11px;@fw;@bc:@ba;color:@ts;@b1 @bd;}',
    "sidebar_btns": (
        "QPushButton{@bc:@bs;color:@tp;@b1 @bd;border-radius:6px;padding: 5px 12px;font-weight:500;min-height:20px;}\n"
        "QPushButton:hover{@bc:@bh;border-color:@br;}\nQPushButton:pressed{@bc:@bx;}\n"
        "QPushButton:disabled{color:@dt;@bc:@d_bg;border-color:@d_bd;}\nQPushButton:focus{border-color:@ac;}\n"
        'QPushButton[iconOnly="true"]{padding:4px;min-width:24px;min-height:24px;}\n'
        'QPushButton[variant="ghost"]{@bc:transparent;color:@ts;@b1 transparent;}\n'
        'QPushButton[variant="ghost"]:hover{@bc:@bh;color:@tp;border-color:transparent;}\n'
        'QPushButton[variant="ghost"]:disabled{@bc:transparent;border-color:transparent;color:@dt;}'
    ),
    "sidebar": (
        "QFrame#Sidebar{@bc:@bb;border-right:1px solid @bd;}\n"
        "QLabel#AppBrandTitle{font-size:14px;font-weight:700;color:@tp;}\nQLabel#AppBrandSub{font-size:11px;color:@tm;}\n"
        'QLabel[sidebarSection="true"]{font-size:11px;@fw;color:@tm;padding: 8px 8px 3px 8px;}\n'
        "QPushButton#WorkspaceSwitcher{@bc:@bs;color:@tp;@b1 @bd;border-radius:8px;padding: 6px 9px;text-align:left;min-height:36px;}\n"
        "QPushButton#WorkspaceSwitcher:hover{@bc:@bh;border-color:@br;}\nQPushButton#WorkspaceSwitcher:pressed{@bc:@bx;}\n"
        "QLabel#WorkspaceSwitcherTitle{font-size:12.5px;@fw;color:@tp;}\nQLabel#WorkspaceSwitcherSub{font-size:11px;color:@tm;}\n"
        'QPushButton[nav="true"]{text-align:left;padding: 6px 10px;border-radius:6px;@b1 transparent;@bc:transparent;color:@ts;font-size:13px;font-weight:500;min-height:22px;}\n'
        'QPushButton[nav="true"]:hover{@bc:@bh;color:@tp;}\nQPushButton[nav="true"]:checked{@bc:@bx;color:@tp;@fw;}\n'
        'QLabel[navBadge="muted"],QLabel[navBadge="warning"],QLabel[navBadge="accent"]{border-radius:9px;padding: 1px 6px;font-size:11px;@fw;}\n'
        'QLabel[navBadge="muted"]{@bc:@ba;color:@ts;@b1 @bl;}\n'
        'QLabel[navBadge="warning"]{@bc:@ws;color:@wr;@b1 @wb;}\nQLabel[navBadge="accent"]{@bc:@as;color:@ac;@b1 @ab;}'
    ),
    "header_bar": "QFrame#PageHeaderBar,QWidget#PageHeaderBar{@bc:@bw;border:none;border-bottom:1px solid @bd;}",
    "toolbar": 'QFrame[toolbar="true"]{@bc:transparent;border:none;}',
    "summary_strip": 'QFrame[summaryStrip="true"]{@bc:@ba;@b1 @bl;border-radius:7px;}',
    "card": 'QFrame[card="true"]{@bc:@bs;@b1 @bd;border-radius:8px;}',
    "chrome_extra": (
        'QFrame[actionBar="true"]{@bc:@bs;border-top:1px solid @bd;}\nQFrame[actionBar="danger"]{@bc:@ds;border-top:1px solid @db;}\n'
        "QFrame#TopBar{@bc:@bs;border-bottom:1px solid @bd;}\n"
        'QFrame[statCard="true"]{@bc:@bs;@b1 @bd;border-radius:8px;}\nQFrame[statCard="true"]:hover{border-color:@br;}\n'
        'QLabel[statTitle="true"]{font-size:12px;color:@ts;}\nQLabel[statValue="true"]{font-size:20px;font-weight:700;color:@tp;}'
    ),
    "empty_well": "QFrame#EmptyStateIconWell{@bc:@ba;@b1 @bd;border-radius:24px;}",
    "dropzone": (
        "QFrame#DropZone{@bc:@bs;border:1.5px dashed @br;border-radius:10px;}\n"
        'QFrame#DropZone[compact="true"]{@bc:@bs;border:1px dashed @br;border-radius:8px;}\n'
        'QFrame#DropZone[dragActive="true"]{@bc:@as;border:1.5px dashed @ac;}'
    ),
    "segmented": (
        'QFrame[segmented="true"]{@bc:@ba;@b1 @bd;border-radius:7px;padding:2px;}\n'
        'QPushButton[segment="true"]{@bc:transparent;color:@ts;@b1 transparent;border-radius:5px;padding: 3px 10px;font-size:12px;font-weight:500;min-height:20px;}\n'
        'QPushButton[segment="true"]:hover{color:@tp;@bc:transparent;border-color:transparent;}\n'
        'QPushButton[segment="true"]:checked{@bc:@bs;color:@tp;@b1 @bd;@fw;}'
    ),
    "btns_core": (
        "QPushButton,QToolButton{@bc:@bs;color:@tp;@b1 @bd;border-radius:6px;padding: 5px 12px;font-weight:500;min-height:20px;}\n"
        "QPushButton:hover,QToolButton:hover{@bc:@bh;border-color:@br;}\nQPushButton:pressed,QToolButton:pressed{@bc:@bx;}\n"
        "QPushButton:disabled,QToolButton:disabled{color:@dt;@bc:@d_bg;border-color:@d_bd;}\nQPushButton:focus,QToolButton:focus{border-color:@ac;}\n"
        'QPushButton[size="sm"],QPushButton[compact="true"],QToolButton[size="sm"],QToolButton[compact="true"]{padding: 3px 9px;font-size:12px;min-height:18px;}\n'
        'QPushButton[iconOnly="true"],QToolButton[iconOnly="true"]{padding:4px;min-width:24px;min-height:24px;}'
    ),
    "btns_split": (
        'QToolButton[popupMode="1"]{padding-right:26px;}\n'
        "QToolButton::menu-button{border:none;border-left:1px solid @bd;border-top-right-radius:6px;border-bottom-right-radius:6px;width:22px;@bc:transparent;}\n"
        "QToolButton::menu-button:hover{@bc:@bh;}\n"
        "QToolButton::menu-indicator{subcontrol-origin:padding;subcontrol-position:right center;right:6px;width:12px;}\n"
        "QPushButton::menu-indicator{subcontrol-origin:padding;subcontrol-position:right center;right:8px;width:12px;}"
    ),
    "tabwidget_pane": (
        'QTabWidget::pane,QTabWidget[subtabs="true"]::pane,QTabWidget#TablesWorkTabs::pane{@b1 @bd;border-radius:8px;@bc:@bs;top:-1px;}\n'
        'QTabWidget[borderless="true"]::pane{border:none;@bc:transparent;top:0px;}\n'
        'QTabWidget[subtabs="true"] QTabBar::tab{padding: 5px 12px;font-size:12px;margin-right:2px;}\n'
        "QTabWidget#TablesWorkTabs QTabBar::tab{padding: 7px 14px;font-size:13px;}"
    ),
    "groupbox": "QGroupBox{@bc:@bs;@b1 @bd;border-radius:8px;margin-top:10px;padding: 12px 12px 10px 12px;@fw;color:@tp;}\nQGroupBox::title{subcontrol-origin:margin;subcontrol-position:top left;left:10px;padding: 0 6px;color:@ts;}",
    "lists": (
        "QListWidget,QListView{@bc:@bs;color:@tp;@b1 @bd;border-radius:8px;padding:4px;outline:none;}\n"
        "QListWidget::item,QListView::item{padding: 6px 9px;border-radius:6px;margin: 1px 0px;color:@tp;}\n"
        "QListWidget::item:hover,QListView::item:hover{@bc:@bh;}\nQListWidget::item:selected,QListView::item:selected{@bc:@bx;color:@tp;@fw;}"
    ),
    "tables_studio": (
        "QFrame#TablesSourcePanel{@bc:@bs;@b1 @bd;border-radius:8px;}\nQListWidget#TablesSourceList{@bc:@bs;border:none;border-radius:6px;padding:2px;}\n"
        "QListWidget#TablesSourceList::item{@bc:transparent;@b1 transparent;border-radius:6px;padding: 6px 8px;margin: 1px 0px;}\n"
        "QListWidget#TablesSourceList::item:hover{@bc:@bh;}\nQListWidget#TablesSourceList::item:selected{@bc:@bx;border-color:@br;color:@tp;@fw;}"
    ),
    "progress": "QProgressBar{@bc:@ba;@b1 @bd;border-radius:5px;text-align:center;height:12px;color:@tp;font-size:11px;}\nQProgressBar::chunk{@bc:@ac;border-radius:4px;}",
    "filter_pills": (
        'QPushButton[filterPill="true"]{@bc:@ba;color:@ts;@b1 @bd;border-radius:13px;padding: 3px 11px;font-size:12px;@fw;min-height:18px;}\n'
        'QPushButton[filterPill="true"]:hover{@bc:@bh;color:@tp;border-color:@br;}\n'
        'QPushButton[filterPill="true"]:checked{@bc:@as;color:@ac;border-color:@ab;}\n'
        'QPushButton[filterPill="true"][pillTone="danger"]:checked{@bc:@ds;color:@dg;border-color:@db;}\n'
        'QPushButton[filterPill="true"][pillTone="success"]:checked{@bc:@ss;color:@sc;border-color:@sb;}'
    ),
    "menus": (
        "QMenu{@bc:@bs;color:@tp;@b1 @bd;border-radius:8px;padding:4px;}\nQMenu::item{padding: 6px 24px 6px 12px;border-radius:5px;color:@tp;}\n"
        "QMenu::item:selected{@bc:@bh;color:@tp;}\nQMenu::item:disabled{color:@tm;}\n"
        "QMenu::separator{height:1px;@bc:@bl;margin: 4px 8px;}\nQMenu::indicator{width:14px;height:14px;margin-left:6px;}"
    ),
    "splitter": (
        "QSplitter::handle{@bc:transparent;}\nQSplitter::handle:horizontal{width:5px;margin: 4px 2px;@bc:transparent;border-left:1px solid @bl;}\n"
        "QSplitter::handle:vertical{height:5px;margin: 2px 4px;@bc:transparent;border-top:1px solid @bl;}\nQSplitter::handle:hover{@bc:@as;border-color:@ac;}"
    ),
    "statusbar": "QStatusBar{@bc:@bw;border-top:1px solid @bd;color:@ts;font-size:12px;}",
    "tooltip": "QToolTip{@bc:@bs;color:@tp;@b1 @br;border-radius:6px;padding: 5px 8px;font-size:12px;}",
    "combo_popup": "QComboBoxPrivateContainer,QAbstractItemView{@bc:@bs;color:@tp;@b1 @bd;border-radius:6px;padding:3px;selection-background-color:@bx;selection-color:@tp;outline:none;}",
}


@lru_cache(maxsize=128)
def _build_section_cached(section: str, norm_theme: str, eff_preset: str, eff_density: str) -> str:
    tok = _tokens(norm_theme, eff_preset, eff_density)
    if section in _SECTION_TEMPLATES:
        return _render(_SECTION_TEMPLATES[section], tok)
    if section == "badges":
        return _build_badges_css(tok)
    if section == "compare_ab":
        return _build_compare_ab_css(tok)
    if section == "scrollbars":
        return _build_scrollbars_css(tok)
    if section.startswith("checks:"):
        sel = "QCheckBox,QRadioButton" if "radio" in section else "QCheckBox"
        dis = "QCheckBox:disabled,QRadioButton:disabled" if "radio" in section else "QCheckBox:disabled"
        return _render(f"{sel}{{spacing:7px;color:@tp;background:transparent;}}\n{dis}{{color:@dt;}}", tok)
    if section.startswith("btn:"):
        return _build_btn_variant_css(tok, section[4:])
    if section.startswith("inputs:"):
        return _build_inputs_css(tok, section[7:], include_combo_popup=False)
    if section.startswith("inputs_full:"):
        return _build_inputs_css(tok, section[12:], include_combo_popup=True)
    if section.startswith("tabbar:"):
        return _build_tabbar_css(tok, section[7:])
    if section in ("tables", "tables_with_tree"):
        vsel = "QTableView,QTableWidget,QTreeView,QTreeWidget" if section == "tables_with_tree" else "QTableView,QTableWidget"
        isel = "QTableView::item,QTableWidget::item,QTreeView::item,QTreeWidget::item" if section == "tables_with_tree" else "QTableView::item,QTableWidget::item"
        return _render(
            f"{vsel}{{@bc:@bs;alternate-background-color:@bg;color:@tp;@b1 @bd;border-radius:8px;gridline-color:transparent;selection-background-color:@bx;selection-color:@tp;outline:none;}}\n"
            f"{isel}{{padding: @ip;border:none;}}\nQHeaderView{{@bc:@ba;border:none;}}\n"
            "QHeaderView::section{@bc:@ba;color:@ts;border:none;border-right:1px solid @bl;border-bottom:1px solid @bd;padding: @hp;@fw;font-size:12px;}\n"
            "QHeaderView::section:hover{@bc:@bh;color:@tp;}\nQHeaderView::section:last{border-right:none;}\n"
            "QTableCornerButton::section{@bc:@ba;border:none;border-right:1px solid @bl;border-bottom:1px solid @bd;}",
            tok,
        )
    return ""


def _join_sections(sections: tuple[str, ...], norm_theme: str, eff_preset: str, eff_density: str) -> str:
    return "\n\n".join(part for sec in sections if (part := _build_section_cached(sec, norm_theme, eff_preset, eff_density)))


_VIEW_SECTIONS: dict[str, tuple[str, ...]] = {
    "library": ("base", "btns_core", "btns_split", "btn:primary", "btn:danger-outline", "btn:ghost", "metric_pill", "header_bar", "toolbar", "empty_well", "inputs:combo,line", "tables"),
    "import": ("base", "badges", "btns_core", "btns_split", "btn:primary", "btn:outline", "btn:ghost", "header_bar", "summary_strip", "empty_well", "dropzone", "checks:check", "tables", "progress", "scrollbars"),
    "tables": ("base", "badges", "btns_core", "btns_split", "btn:primary", "btn:outline", "btn:ghost", "btn:danger-outline", "header_bar", "toolbar", "summary_strip", "card", "empty_well", "dropzone", "divider", "inputs:combo,line", "checks:check,radio", "lists", "tables_studio", "tables", "progress", "scrollbars"),
    "compare": ("base", "badges", "btns_core", "btns_split", "btn:primary", "btn:outline", "btn:ghost", "header_bar", "summary_strip", "empty_well", "segmented", "inputs:combo,line,plain", "checks:check", "tables", "progress", "compare_ab", "filter_pills", "scrollbars"),
    "duplicates": ("base", "badges", "btns_core", "btns_split", "btn:primary", "btn:danger", "btn:ghost", "header_bar", "toolbar", "empty_well", "segmented", "inputs:line", "tables"),
    "settings": ("base", "mono", "badges", "btns_core", "btn:primary", "btn:danger-outline", "header_bar", "card", "empty_well", "inputs:combo,line,plain,spin", "checks:check", "lists", "tables", "scrollbars"),
    "all": ("base", "base_extra", "mono", "badges", "metric_pill", "header_bar", "toolbar", "summary_strip", "card", "chrome_extra", "empty_well", "dropzone", "divider", "segmented", "btns_core", "btns_split", "btn:primary", "btn:accent", "btn:success", "btn:danger", "btn:danger-outline", "btn:danger-ghost", "btn:ghost", "btn:outline", "inputs_full:combo,line,plain,spin,text", "checks:check,radio", "tabbar:normal", "groupbox", "lists", "tables_studio", "tables_with_tree", "progress", "compare_ab", "filter_pills", "scrollbars"),
}

_SIDEBAR_SECTIONS = ("sidebar_base", "sidebar_badge_muted", "sidebar_btns", "divider", "sidebar", "tooltip")
_POPUP_DIALOG_SECTIONS = ("dialog_window", "base", "mono", "badges", "btns_core", "btn:primary", "btn:danger", "btn:danger-outline", "btn:ghost", "btn:outline", "inputs:combo,line,plain,spin", "checks:check,radio", "tables", "scrollbars", "card", "summary_strip", "tooltip")
_POPUP_MENU_SECTIONS = ("menus", "tooltip")
_POPUP_COMBO_SECTIONS = ("combo_popup", "scrollbars")
_FULL_SECTIONS = (
    "global_window", "base", "base_extra", "mono", "badges", "metric_pill", "divider", "sidebar", "header_bar",
    "toolbar", "summary_strip", "card", "chrome_extra", "empty_well", "dropzone", "segmented", "btns_core",
    "btns_split", "btn:primary", "btn:accent", "btn:success", "btn:danger", "btn:danger-outline", "btn:danger-ghost",
    "btn:ghost", "btn:outline", "inputs_full:combo,line,plain,spin,text", "checks:check,radio", "tabwidget_pane",
    "tabbar:normal", "groupbox", "lists", "tables_studio", "tables_with_tree", "progress", "compare_ab",
    "filter_pills", "menus", "scrollbars", "splitter", "statusbar", "tooltip",
)


@lru_cache(maxsize=64)
def _build_scope_cached(scope_key: str, norm_theme: str, eff_preset: str, eff_density: str) -> str:
    if scope_key == "sidebar":
        return _join_sections(_SIDEBAR_SECTIONS, norm_theme, eff_preset, eff_density)
    if scope_key == "popup:menu":
        return _join_sections(_POPUP_MENU_SECTIONS, norm_theme, eff_preset, eff_density)
    if scope_key == "popup:combo":
        return _join_sections(_POPUP_COMBO_SECTIONS, norm_theme, eff_preset, eff_density)
    if scope_key == "popup:dialog":
        return _join_sections(_POPUP_DIALOG_SECTIONS, norm_theme, eff_preset, eff_density)
    if scope_key == "statusbar":
        return _build_section_cached("statusbar", norm_theme, eff_preset, eff_density)
    if scope_key.startswith("tabbar:"):
        return _build_section_cached(scope_key, norm_theme, eff_preset, eff_density)
    if scope_key.startswith("view:"):
        return _join_sections(_VIEW_SECTIONS.get(scope_key[5:], _VIEW_SECTIONS["all"]), norm_theme, eff_preset, eff_density)
    return _join_sections(_FULL_SECTIONS, norm_theme, eff_preset, eff_density)


@lru_cache(maxsize=8)
def _build_stylesheet_cached(norm_theme: str, eff_preset: str, eff_density: str) -> str:
    return _join_sections(_FULL_SECTIONS, norm_theme, eff_preset, eff_density)


def build_sidebar_stylesheet(theme: str = "light", *, preset: Optional[str] = None, density: Optional[str] = None) -> str:
    """Build scoped QSS stylesheet for the navigation sidebar."""
    return _build_scope_cached("sidebar", *_normalize_args(theme, preset, density))


def build_view_stylesheet(theme: str = "light", view_key: str = "all", *, preset: Optional[str] = None, density: Optional[str] = None) -> str:
    """Build scoped QSS stylesheet for a specific view or all views."""
    key = (view_key or "all").strip().lower()
    if key not in _VALID_VIEWS:
        key = "all"
    return _build_scope_cached(f"view:{key}", *_normalize_args(theme, preset, density))


def build_popup_stylesheet(theme: str = "light", kind: str = "dialog", *, preset: Optional[str] = None, density: Optional[str] = None) -> str:
    """Build scoped QSS stylesheet for popup menus or modal dialogs."""
    norm_kind = (kind or "dialog").strip().lower()
    if norm_kind not in _VALID_POPUP_KINDS:
        norm_kind = "dialog"
    return _build_scope_cached(f"popup:{norm_kind}", *_normalize_args(theme, preset, density))


def build_tabbar_stylesheet(theme: str = "light", variant: str = "normal", *, preset: Optional[str] = None, density: Optional[str] = None) -> str:
    """Build minimal QSS stylesheet for ``QTabBar`` instances."""
    norm_var = (variant or "normal").strip().lower()
    if norm_var not in _VALID_TABBAR_VARIANTS:
        norm_var = "normal"
    return _build_scope_cached(f"tabbar:{norm_var}", *_normalize_args(theme, preset, density))


def build_statusbar_stylesheet(theme: str = "light", *, preset: Optional[str] = None, density: Optional[str] = None) -> str:
    """Build minimal QSS stylesheet for ``QStatusBar``."""
    return _build_scope_cached("statusbar", *_normalize_args(theme, preset, density))


def build_stylesheet(theme: str = "light", *, preset: Optional[str] = None, density: Optional[str] = None) -> str:
    """Build complete Qt6 QSS stylesheet for active/requested preset & density."""
    return _build_stylesheet_cached(*_normalize_args(theme, preset, density))
