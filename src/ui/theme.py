"""Option B (Linear / Obsidian Pro) monochrome-first Light & Dark theme system.

Provides:
- Complete Light ("Paper Monochrome") and Dark ("Obsidian Graphite") design
  tokens with strict neutral surfaces, Ink/Ivory primary CTAs, surgical
  periwinkle accents, and subtle semantic row tints.
- Refined Windows typography helpers (Segoe UI Variable -> Microsoft YaHei UI,
  Cascadia Mono -> Consolas).
- Clean Qt6 QSS stylesheet deliberately free of conflicting indicator /
  arrow / single-cell-hover rules so ``AppProxyStyle`` and
  ``ModernItemDelegate`` render razor-sharp native-grade controls.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtGui import QFont, QFontDatabase

UI_FONT_FAMILIES: tuple[str, ...] = (
    "Segoe UI Variable Text",
    "Segoe UI",
    "Microsoft YaHei UI",
    "PingFang SC",
)

MONO_FONT_FAMILIES: tuple[str, ...] = (
    "Cascadia Mono",
    "JetBrains Mono",
    "Consolas",
    "Courier New",
)

UI_FONT_CSS: str = (
    '"Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif'
)
MONO_FONT_CSS: str = '"Cascadia Mono", "JetBrains Mono", "Consolas", monospace'


LIGHT_PALETTE: dict[str, str] = {
    # Native Win11 DWM chrome
    "win32_caption": "#FAFAFA",
    "win32_border": "#E4E4E7",
    # Surface hierarchy (3 clear tonal layers)
    "bg_sidebar": "#F5F5F6",
    "bg_window": "#FAFAFA",
    "bg_surface": "#FFFFFF",
    "bg_surface_alt": "#F4F4F5",
    "bg_input": "#FFFFFF",
    "bg_hover": "#EFEFF1",
    "bg_selected": "#EBECEF",
    "bg_group_band": "#FAFAFB",
    # Hairline borders
    "border_subtle": "#EFEFF2",
    "border_default": "#E4E4E7",
    "border": "#E4E4E7",
    "border_strong": "#D4D4D8",
    # Typography
    "text_primary": "#09090B",
    "text_secondary": "#52525B",
    "text_muted": "#A1A1AA",
    # Monochrome Ink primary CTA
    "cta_bg": "#18181B",
    "cta_hover": "#27272A",
    "cta_pressed": "#09090B",
    "cta_text": "#FFFFFF",
    # Surgical Linear periwinkle accent (focus rings, active bars, checks)
    "accent": "#5E6AD2",
    "accent_hover": "#4F5BC4",
    "accent_pressed": "#434EB3",
    "accent_soft": "#EFF0FC",
    "accent_border": "#C7CCF4",
    "accent_text": "#FFFFFF",
    # Semantic tones (desaturated surgical)
    "success": "#15803D",
    "success_hover": "#166534",
    "success_pressed": "#14532D",
    "success_soft": "#F0FDF4",
    "success_border": "#BBF7D0",
    "success_cta_bg": "#15803D",
    "success_cta_hover": "#166534",
    "success_cta_pressed": "#14532D",
    "warning": "#B45309",
    "warning_soft": "#FFFBEB",
    "warning_border": "#FDE68A",
    "danger": "#B91C1C",
    "danger_hover": "#991B1B",
    "danger_pressed": "#7F1D1D",
    "danger_soft": "#FEF2F2",
    "danger_border": "#FECACA",
    "danger_cta_bg": "#B91C1C",
    "danger_cta_hover": "#991B1B",
    "danger_cta_pressed": "#7F1D1D",
    "purple": "#6D28D9",
    "purple_soft": "#F5F3FF",
    "purple_border": "#DDD6FE",
    # Subtle table row semantic washes
    "row_tint_matched": "#F6FBF7",
    "row_tint_missing": "#FEF7F7",
    "row_tint_checked": "#FEF2F2",
    # Controls & icon tokens
    "btn_disabled_bg": "#F4F4F5",
    "btn_disabled_border": "#E4E4E7",
    "btn_disabled_text": "#8C8C96",
    "ctrl_disabled_border": "#94949E",
    "ctrl_disabled_glyph": "#6E6E77",
    "ctrl_border": "#A1A1AA",
    "scrollbar_rest": "#D4D4D8",
    "scrollbar_hover": "#A1A1AA",
    "scrollbar": "#D4D4D8",
    "icon_default": "#52525B",
    "icon_hover": "#09090B",
    "icon_active": "#5E6AD2",
    "icon_muted": "#A1A1AA",
}


DARK_PALETTE: dict[str, str] = {
    # Native Win11 DWM chrome
    "win32_caption": "#0B0C0E",
    "win32_border": "#22242A",
    # Surface hierarchy (Obsidian Graphite — zero blue-navy cast)
    "bg_sidebar": "#0E0F12",
    "bg_window": "#111216",
    "bg_surface": "#16181D",
    "bg_surface_alt": "#1C1F26",
    "bg_input": "#0E0F12",
    "bg_hover": "#20232B",
    "bg_selected": "#232635",
    "bg_group_band": "#13151A",
    # Hairline borders
    "border_subtle": "#1E2028",
    "border_default": "#262933",
    "border": "#262933",
    "border_strong": "#353946",
    # Typography
    "text_primary": "#F4F4F5",
    "text_secondary": "#A1A1AA",
    "text_muted": "#63636E",
    # Monochrome Ivory primary CTA
    "cta_bg": "#F4F4F5",
    "cta_hover": "#FFFFFF",
    "cta_pressed": "#E4E4E7",
    "cta_text": "#09090B",
    # Surgical Linear periwinkle accent
    "accent": "#7C86E8",
    "accent_hover": "#929BF0",
    "accent_pressed": "#6772DE",
    "accent_soft": "#1D2038",
    "accent_border": "#343A68",
    "accent_text": "#FFFFFF",
    # Semantic tones
    "success": "#4ADE80",
    "success_hover": "#22C55E",
    "success_pressed": "#16A34A",
    "success_soft": "#102419",
    "success_border": "#1B432C",
    "success_cta_bg": "#15803D",
    "success_cta_hover": "#16A34A",
    "success_cta_pressed": "#166534",
    "warning": "#FBBF24",
    "warning_soft": "#261E0F",
    "warning_border": "#473616",
    "danger": "#FB7185",
    "danger_hover": "#F43F5E",
    "danger_pressed": "#E11D48",
    "danger_soft": "#2A1318",
    "danger_border": "#4E1F29",
    "danger_cta_bg": "#DC2626",
    "danger_cta_hover": "#EF4444",
    "danger_cta_pressed": "#B91C1C",
    "purple": "#A78BFA",
    "purple_soft": "#201833",
    "purple_border": "#382A5C",
    # Subtle table row semantic washes
    "row_tint_matched": "#111E17",
    "row_tint_missing": "#221417",
    "row_tint_checked": "#261418",
    # Controls & icon tokens
    "btn_disabled_bg": "#1C1F26",
    "btn_disabled_border": "#262933",
    "btn_disabled_text": "#71717A",
    "ctrl_disabled_border": "#5D6273",
    "ctrl_disabled_glyph": "#8A8F9E",
    "ctrl_border": "#565B6E",
    "scrollbar_rest": "#2E313D",
    "scrollbar_hover": "#4B5062",
    "scrollbar": "#2E313D",
    "icon_default": "#A1A1AA",
    "icon_hover": "#F4F4F5",
    "icon_active": "#7C86E8",
    "icon_muted": "#52525B",
}


FLUENT_LIGHT_PALETTE: dict[str, str] = {
    **LIGHT_PALETTE,
    "win32_caption": "#F3F3F3",
    "win32_border": "#E0E3E8",
    "bg_sidebar": "#F0F2F5",
    "bg_window": "#F3F3F3",
    "bg_surface": "#FFFFFF",
    "bg_surface_alt": "#F9FAFB",
    "bg_input": "#FFFFFF",
    "bg_hover": "#EAECEF",
    "bg_selected": "#E3ECFA",
    "bg_group_band": "#F7F8FA",
    "border_subtle": "#ECEEF2",
    "border_default": "#E0E3E8",
    "border": "#E0E3E8",
    "border_strong": "#C8CDD6",
    "cta_bg": "#0F6CBD",
    "cta_hover": "#115EA3",
    "cta_pressed": "#0C4E8A",
    "cta_text": "#FFFFFF",
    "accent": "#0F6CBD",
    "accent_hover": "#115EA3",
    "accent_pressed": "#0C4E8A",
    "accent_soft": "#EBF3FC",
    "accent_border": "#B4D6FA",
    "accent_text": "#FFFFFF",
    "icon_active": "#0F6CBD",
}

FLUENT_DARK_PALETTE: dict[str, str] = {
    **DARK_PALETTE,
    "win32_caption": "#1C1C1C",
    "win32_border": "#30333A",
    "bg_sidebar": "#1A1C1F",
    "bg_window": "#202124",
    "bg_surface": "#292B2F",
    "bg_surface_alt": "#313338",
    "bg_input": "#1E2024",
    "bg_hover": "#363940",
    "bg_selected": "#28374D",
    "bg_group_band": "#24262A",
    "border_subtle": "#2E3036",
    "border_default": "#383B42",
    "border": "#383B42",
    "border_strong": "#4A4E58",
    "cta_bg": "#2B7DE9",
    "cta_hover": "#3B8BF5",
    "cta_pressed": "#1D6AD2",
    "cta_text": "#FFFFFF",
    "accent": "#3B82F6",
    "accent_hover": "#60A5FA",
    "accent_pressed": "#2563EB",
    "accent_soft": "#17253D",
    "accent_border": "#2B4C7E",
    "accent_text": "#FFFFFF",
    "btn_disabled_bg": "#2C2E33",
    "btn_disabled_border": "#383B42",
    "btn_disabled_text": "#7D828E",
    "ctrl_disabled_border": "#606572",
    "ctrl_disabled_glyph": "#989EA9",
    "ctrl_border": "#5D6270",
    "icon_active": "#3B82F6",
}

_ACTIVE_PRESET: str = "linear"
_ACTIVE_DENSITY: str = "comfortable"


def _normalize_preset(preset: Optional[str] = None) -> str:
    raw = _ACTIVE_PRESET if preset is None else str(preset)
    return "fluent" if raw.strip().lower() == "fluent" else "linear"


def _normalize_density(density: Optional[str] = None) -> str:
    raw = _ACTIVE_DENSITY if density is None else str(density)
    return "compact" if raw.strip().lower() == "compact" else "comfortable"


def set_active_appearance(preset: str = "linear", density: str = "comfortable") -> None:
    """Set module-wide active UI preset (``linear`` | ``fluent``) and table density."""
    global _ACTIVE_PRESET, _ACTIVE_DENSITY
    _ACTIVE_PRESET = "fluent" if str(preset).strip().lower() == "fluent" else "linear"
    _ACTIVE_DENSITY = "compact" if str(density).strip().lower() == "compact" else "comfortable"


def get_active_preset() -> str:
    """Return active UI preset (``'linear'`` or ``'fluent'``)."""
    return _ACTIVE_PRESET


def get_active_density() -> str:
    """Return active table density (``'comfortable'`` or ``'compact'``)."""
    return _ACTIVE_DENSITY


def get_table_row_height(density: Optional[str] = None) -> int:
    """Return default table row height in pixels for the given or active density."""
    return 30 if _normalize_density(density) == "compact" else 36


def get_palette(theme: str = "light", preset: Optional[str] = None) -> dict[str, str]:
    """Return color tokens for ``'light'``/``'dark'`` and ``'linear'``/``'fluent'``."""
    eff_preset = _normalize_preset(preset)
    is_dark = theme == "dark"
    if eff_preset == "fluent":
        return FLUENT_DARK_PALETTE if is_dark else FLUENT_LIGHT_PALETTE
    return DARK_PALETTE if is_dark else LIGHT_PALETTE


def _pick_installed_family(candidates: tuple[str, ...], fallback: str) -> str:
    try:
        available = set(QFontDatabase.families())
        for name in candidates:
            if name in available:
                return name
    except Exception:
        pass
    return fallback


def get_ui_font(
    point_size: float = 9.5,
    weight: Optional[QFont.Weight] = None,
) -> QFont:
    """Return the refined UI sans font cascading Segoe UI Variable -> YaHei UI."""
    primary = _pick_installed_family(UI_FONT_FAMILIES, "Microsoft YaHei UI")
    font = QFont(primary)
    font.setFamilies(list(UI_FONT_FAMILIES))
    font.setPointSizeF(point_size)
    if weight is not None:
        font.setWeight(weight)
    return font


def get_mono_font(
    point_size: float = 9.5,
    weight: QFont.Weight = QFont.Weight.DemiBold,
) -> QFont:
    """Return crisp monospace font (Cascadia Mono -> Consolas) for codes & counts."""
    primary = _pick_installed_family(MONO_FONT_FAMILIES, "Consolas")
    font = QFont(primary)
    font.setFamilies(list(MONO_FONT_FAMILIES))
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setFixedPitch(True)
    font.setPointSizeF(point_size)
    font.setWeight(weight)
    return font


from src.ui.theme_qss import (  # noqa: E402
    _build_stylesheet_cached,
    build_popup_stylesheet,
    build_sidebar_stylesheet,
    build_statusbar_stylesheet,
    build_stylesheet,
    build_tabbar_stylesheet,
    build_view_stylesheet,
)
