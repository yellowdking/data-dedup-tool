"""Native Windows 11/10 DWM titlebar & window chrome styler.

Safely synchronizes native window titlebars, captions, text colors, rounded
corners, and borders across ``QMainWindow`` and all top-level ``QDialog``
windows using 64-bit safe ``ctypes`` bindings for ``dwmapi.DwmSetWindowAttribute``.

Strictly guarded for offscreen/CI/non-Windows platforms: never invokes Win32
APIs unless ``sys.platform == "win32"``, ``QGuiApplication.platformName() ==
"windows"``, and ``user32.IsWindow(hwnd)`` confirms a real native HWND.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Optional

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget

from src.ui.theme import get_palette

# DWM window attributes (Windows 10 1809+ & Windows 11 22000+)
DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1: int = 19
DWMWA_USE_IMMERSIVE_DARK_MODE: int = 20
DWMWA_WINDOW_CORNER_PREFERENCE: int = 33
DWMWA_BORDER_COLOR: int = 34
DWMWA_CAPTION_COLOR: int = 35
DWMWA_TEXT_COLOR: int = 36

DWMWCP_ROUND: int = 2

# SetWindowPos flags for Win10 live theme repaint nudge
SWP_NOSIZE: int = 0x0001
SWP_NOMOVE: int = 0x0002
SWP_NOZORDER: int = 0x0004
SWP_NOACTIVATE: int = 0x0010
SWP_FRAMECHANGED: int = 0x0020

_STYLER_ATTR = "_win32_window_styler"
_DWM_THEME_PROP = "_win32_dwm_theme"
_DWM_BLEND_CACHE_PROP = "_win32_dwm_blend_cache"
_DWM_CORNER_PROP = "_win32_dwm_corner_done"
_DWMAPI_CACHE: Optional[object] = None
_USER32_CACHE: Optional[object] = None
_GDI32_CACHE: Optional[object] = None


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    """Parse ``#RRGGBB`` or ``#RGB`` into an ``(r, g, b)`` 0..255 tuple."""
    raw = str(hex_color or "").strip()
    if raw.startswith("#"):
        raw = raw[1:]
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def hex_to_colorref(hex_color: str) -> int:
    """Convert ``#RRGGBB`` (or ``#RGB``) hex string to Win32 BGR ``COLORREF``.

    Win32 ``COLORREF`` layout is ``0x00BBGGRR`` (blue in high byte, red in low
    byte). Raises ``ValueError`` for malformed color strings.
    """
    r, g, b = _hex_to_rgb(hex_color)
    return (b << 16) | (g << 8) | r


def _lerp_colorref(hex_from: str, hex_to: str, t: float) -> int:
    """Linearly interpolate two hex colors at clamped ``t`` into BGR ``COLORREF``."""
    clamped = 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else float(t))
    r0, g0, b0 = _hex_to_rgb(hex_from)
    r1, g1, b1 = _hex_to_rgb(hex_to)
    r = round(r0 + (r1 - r0) * clamped)
    g = round(g0 + (g1 - g0) * clamped)
    b = round(b0 + (b1 - b0) * clamped)
    return ((b & 0xFF) << 16) | ((g & 0xFF) << 8) | (r & 0xFF)


def _get_windows_build() -> int:
    if sys.platform != "win32":
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


def is_windows_native_platform() -> bool:
    """Return True only when running on Windows with the native ``windows`` QPA."""
    if sys.platform != "win32":
        return False
    if QGuiApplication.instance() is None:
        return False
    try:
        return QGuiApplication.platformName().lower() == "windows"
    except Exception:
        return False


def _load_win32_dlls() -> tuple[Optional[object], Optional[object]]:
    """Lazily initialize 64-bit safe ``dwmapi`` and ``user32`` ctypes handles."""
    global _DWMAPI_CACHE, _USER32_CACHE
    if sys.platform != "win32":
        return None, None
    if _DWMAPI_CACHE is not None and _USER32_CACHE is not None:
        return _DWMAPI_CACHE, _USER32_CACHE
    try:
        from ctypes import wintypes

        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL

        _DWMAPI_CACHE = dwmapi
        _USER32_CACHE = user32
        return dwmapi, user32
    except Exception:
        return None, None


def _load_gdi32_dll() -> Optional[object]:
    """Lazily initialize 64-bit safe ``gdi32`` ctypes handle."""
    global _GDI32_CACHE
    if sys.platform != "win32":
        return None
    if _GDI32_CACHE is not None:
        return _GDI32_CACHE
    try:
        from ctypes import wintypes

        gdi32 = ctypes.WinDLL("gdi32")
        gdi32.GdiFlush.argtypes = []
        gdi32.GdiFlush.restype = wintypes.BOOL
        _GDI32_CACHE = gdi32
        return gdi32
    except Exception:
        return None


def flush_win32_gdi() -> bool:
    """Flush pending Win32 GDI batches (``QWindowsBackingStore`` ``BitBlt``) to DXGI."""
    if not is_windows_native_platform():
        return False
    gdi32 = _load_gdi32_dll()
    if gdi32 is None:
        return False
    try:
        return bool(gdi32.GdiFlush())  # type: ignore[attr-defined]
    except Exception:
        return False


def _is_styleable_window(widget: QWidget) -> bool:
    """Filter out popups, tooltips, menus, and frameless transient windows."""
    if not isinstance(widget, QWidget) or not widget.isWindow():
        return False
    flags = widget.windowFlags()
    # FramelessWindowHint is an independent flag bit outside WindowType_Mask
    if bool(flags & Qt.WindowType.FramelessWindowHint):
        return False
    # Window types share the low Window (0x01) bit, so compare via WindowType_Mask!
    wtype = flags & Qt.WindowType.WindowType_Mask
    if wtype in (
        Qt.WindowType.Popup,
        Qt.WindowType.ToolTip,
        Qt.WindowType.SplashScreen,
        Qt.WindowType.SubWindow,
    ):
        return False
    return True


def _dwm_set_dword(dwmapi: object, hwnd: int, attr: int, value: int) -> int:
    c_val = ctypes.c_uint32(value & 0xFFFFFFFF)
    return int(
        dwmapi.DwmSetWindowAttribute(  # type: ignore[attr-defined]
            hwnd,
            attr,
            ctypes.byref(c_val),
            ctypes.sizeof(c_val),
        )
    )


def _resolve_styleable_hwnd(
    widget: QWidget,
) -> Optional[tuple[int, object, object]]:
    """Validate platform/widget guards and return ``(hwnd, dwmapi, user32)``."""
    if not is_windows_native_platform():
        return None
    if not _is_styleable_window(widget):
        return None
    # Never force premature native handle creation for hidden widgets
    if not widget.testAttribute(Qt.WidgetAttribute.WA_WState_Created) and not widget.isVisible():
        return None

    dwmapi, user32 = _load_win32_dlls()
    if dwmapi is None or user32 is None:
        return None

    try:
        hwnd = int(widget.winId())
    except Exception:
        return None
    if not hwnd or not bool(user32.IsWindow(hwnd)):  # type: ignore[attr-defined]
        return None
    return hwnd, dwmapi, user32


def _dwm_set_dark_mode(dwmapi: object, hwnd: int, dark_flag: int) -> None:
    hr = _dwm_set_dword(dwmapi, hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, dark_flag)
    if hr != 0:
        _dwm_set_dword(dwmapi, hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1, dark_flag)


def _nudge_win10_frame(user32: object, hwnd: int) -> None:
    """Nudge Windows 10 non-client frame repaint on live theme switch."""
    user32.SetWindowPos(  # type: ignore[attr-defined]
        hwnd,
        0,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )


def _parse_blend_cache(
    raw: object,
) -> tuple[Optional[int], Optional[int], Optional[int], Optional[int]]:
    if not isinstance(raw, str):
        return None, None, None, None
    parts = raw.split(":")
    if len(parts) != 4:
        return None, None, None, None
    try:
        dark = int(parts[0]) if parts[0] != "" else None
        cap = int(parts[1]) if parts[1] != "" else None
        txt = int(parts[2]) if parts[2] != "" else None
        brd = int(parts[3]) if parts[3] != "" else None
        return dark, cap, txt, brd
    except ValueError:
        return None, None, None, None


def apply_win32_window_theme(
    widget: QWidget,
    theme: str = "light",
    *,
    palette: Optional[dict[str, str]] = None,
) -> bool:
    """Apply native Windows 11/10 DWM titlebar styling to a top-level ``QWidget``.

    Returns ``True`` if DWM attributes were applied, or ``False`` when running
    offscreen, on a non-Windows platform, or when ``widget`` lacks a valid HWND.
    """
    resolved = _resolve_styleable_hwnd(widget)
    if resolved is None:
        return False
    hwnd, dwmapi, user32 = resolved

    norm_theme = "dark" if theme == "dark" else "light"
    p = palette if palette is not None else get_palette(norm_theme)
    build = _get_windows_build()
    dark_flag = 1 if norm_theme == "dark" else 0

    try:
        _dwm_set_dark_mode(dwmapi, hwnd, dark_flag)

        if build >= 22000:
            _dwm_set_dword(dwmapi, hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
            widget.setProperty(_DWM_CORNER_PROP, True)
            caption_hex = p.get("win32_caption", p["bg_window"])
            text_hex = p.get("text_primary", "#F4F4F5" if norm_theme == "dark" else "#09090B")
            border_hex = p.get("win32_border", p["border_default"])
            _dwm_set_dword(dwmapi, hwnd, DWMWA_CAPTION_COLOR, hex_to_colorref(caption_hex))
            _dwm_set_dword(dwmapi, hwnd, DWMWA_TEXT_COLOR, hex_to_colorref(text_hex))
            _dwm_set_dword(dwmapi, hwnd, DWMWA_BORDER_COLOR, hex_to_colorref(border_hex))
        elif build >= 17763 and widget.isVisible():
            _nudge_win10_frame(user32, hwnd)
        widget.setProperty(_DWM_THEME_PROP, norm_theme)
        widget.setProperty(_DWM_BLEND_CACHE_PROP, None)
        return True
    except Exception:
        return False


def blend_win32_window_theme(
    widget: QWidget,
    from_theme: str,
    to_theme: str,
    t: float,
    *,
    from_preset: Optional[str] = None,
    to_preset: Optional[str] = None,
) -> bool:
    """Interpolate native DWM titlebar and border colors at progress ``t`` in ``[0, 1]``."""
    resolved = _resolve_styleable_hwnd(widget)
    if resolved is None:
        return False
    hwnd, dwmapi, user32 = resolved

    clamped = 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else float(t))
    from_norm = "dark" if from_theme == "dark" else "light"
    to_norm = "dark" if to_theme == "dark" else "light"
    p_from = get_palette(from_norm, preset=from_preset)
    p_to = get_palette(to_norm, preset=to_preset)
    build = _get_windows_build()

    dark_flag = 1 if (to_norm == "dark" if clamped >= 0.5 else from_norm == "dark") else 0
    prev_dark, prev_cap, prev_txt, prev_brd = _parse_blend_cache(
        widget.property(_DWM_BLEND_CACHE_PROP)
    )
    if prev_dark is None:
        prop_theme = widget.property(_DWM_THEME_PROP)
        if prop_theme in ("light", "dark"):
            prev_dark = 1 if prop_theme == "dark" else 0

    try:
        if prev_dark != dark_flag:
            _dwm_set_dark_mode(dwmapi, hwnd, dark_flag)
            if 17763 <= build < 22000 and widget.isVisible():
                if prev_dark is not None or clamped >= 0.5:
                    _nudge_win10_frame(user32, hwnd)

        if build >= 22000:
            if not widget.property(_DWM_CORNER_PROP):
                _dwm_set_dword(dwmapi, hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
                widget.setProperty(_DWM_CORNER_PROP, True)

            cap_from = p_from.get("win32_caption", p_from["bg_window"])
            cap_to = p_to.get("win32_caption", p_to["bg_window"])
            brd_from = p_from.get("win32_border", p_from["border_default"])
            brd_to = p_to.get("win32_border", p_to["border_default"])
            txt_from = p_from.get("text_primary", "#F4F4F5" if from_norm == "dark" else "#09090B")
            txt_to = p_to.get("text_primary", "#F4F4F5" if to_norm == "dark" else "#09090B")

            cap_ref = _lerp_colorref(cap_from, cap_to, clamped)
            brd_ref = _lerp_colorref(brd_from, brd_to, clamped)
            if from_norm == to_norm:
                txt_ref = _lerp_colorref(txt_from, txt_to, clamped)
            else:
                txt_ref = hex_to_colorref(txt_to if clamped >= 0.5 else txt_from)

            if cap_ref != prev_cap:
                _dwm_set_dword(dwmapi, hwnd, DWMWA_CAPTION_COLOR, cap_ref)
            if txt_ref != prev_txt:
                _dwm_set_dword(dwmapi, hwnd, DWMWA_TEXT_COLOR, txt_ref)
            if brd_ref != prev_brd:
                _dwm_set_dword(dwmapi, hwnd, DWMWA_BORDER_COLOR, brd_ref)
            widget.setProperty(
                _DWM_BLEND_CACHE_PROP, f"{dark_flag}:{cap_ref}:{txt_ref}:{brd_ref}"
            )
        else:
            widget.setProperty(_DWM_BLEND_CACHE_PROP, f"{dark_flag}:::")

        if clamped >= 1.0:
            widget.setProperty(_DWM_THEME_PROP, to_norm)
        return True
    except Exception:
        return False


class Win32WindowStyler(QObject):
    """App-wide event filter keeping MainWindow and every QDialog DWM-styled."""

    def __init__(self, app: QApplication, theme: str = "light") -> None:
        super().__init__(app)
        self._app = app
        self._theme = "dark" if theme == "dark" else "light"
        app.installEventFilter(self)

    @property
    def theme(self) -> str:
        return self._theme

    def set_theme(self, theme: str, exclude_widget: Optional[QWidget] = None) -> int:
        """Update active theme and re-style all current top-level windows."""
        self._theme = "dark" if theme == "dark" else "light"
        return self.apply_to_all_windows(exclude_widget=exclude_widget)

    def apply_to_all_windows(self, exclude_widget: Optional[QWidget] = None) -> int:
        """Apply current theme to every eligible top-level widget."""
        if not is_windows_native_platform():
            return 0
        count = 0
        for widget in self._app.topLevelWidgets():
            if exclude_widget is not None and widget is exclude_widget:
                continue
            if apply_win32_window_theme(widget, self._theme):
                count += 1
        return count

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        try:
            ev_type = event.type()
            if ev_type == QEvent.Type.WinIdChange:
                if isinstance(watched, QWidget) and _is_styleable_window(watched):
                    apply_win32_window_theme(watched, self._theme)
            elif ev_type == QEvent.Type.Show:
                if isinstance(watched, QWidget) and _is_styleable_window(watched):
                    if watched.property(_DWM_THEME_PROP) != self._theme:
                        apply_win32_window_theme(watched, self._theme)
        except RuntimeError:
            return False
        return False


def install_win32_window_styler(
    app: QApplication,
    theme: str = "light",
) -> Win32WindowStyler:
    """Install (or update) the singleton ``Win32WindowStyler`` on ``app``."""
    existing = getattr(app, _STYLER_ATTR, None)
    if isinstance(existing, Win32WindowStyler):
        existing.set_theme(theme)
        return existing
    styler = Win32WindowStyler(app, theme=theme)
    setattr(app, _STYLER_ATTR, styler)
    styler.apply_to_all_windows()
    return styler


def get_win32_window_styler(
    app: Optional[QApplication] = None,
) -> Optional[Win32WindowStyler]:
    """Return the installed ``Win32WindowStyler`` if present."""
    target = app if app is not None else QApplication.instance()
    if not isinstance(target, QApplication):
        return None
    styler = getattr(target, _STYLER_ATTR, None)
    return styler if isinstance(styler, Win32WindowStyler) else None


def sync_win32_theme(theme: str, exclude_widget: Optional[QWidget] = None) -> int:
    """Synchronize native titlebars across all top-level windows to ``theme``."""
    styler = get_win32_window_styler()
    if styler is not None:
        return styler.set_theme(theme, exclude_widget=exclude_widget)
    app = QApplication.instance()
    if not isinstance(app, QApplication) or not is_windows_native_platform():
        return 0
    count = 0
    for widget in app.topLevelWidgets():
        if exclude_widget is not None and widget is exclude_widget:
            continue
        if apply_win32_window_theme(widget, theme):
            count += 1
    return count
