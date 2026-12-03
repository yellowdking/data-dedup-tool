"""Application configuration management for 数据查重程序.

Handles persistent JSON settings, recent database history, theme preferences,
companion-file extension filters, custom rule paths, window geometry, and
PyInstaller frozen-bundle path resolution.
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .io_utils import DEFAULT_COMPANION_EXTENSIONS_LIST

APP_NAME = "数据查重程序"
APP_DIR_NAME = "DataDedupTool"

DEFAULT_COMPANION_EXTENSIONS: List[str] = list(DEFAULT_COMPANION_EXTENSIONS_LIST)

_VALID_THEMES = {"light", "dark", "system"}
_VALID_UI_PRESETS = {"linear", "fluent"}
_VALID_TABLE_DENSITIES = {"comfortable", "compact"}
_VALID_DUPLICATES_VIEW_MODES = {"flat", "grouped"}
_VALID_DEDUP_STRATEGIES = {
    "keep_earliest",
    "keep_latest",
    "keep_highest_tag_score",
    "keep_longest_name",
}
_TABLE_COL_MIN_WIDTH = 36
_TABLE_COL_MAX_WIDTH = 1600
_DB_FILE_SUFFIXES = (".sqlite3", ".sqlite", ".db")
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_INVALID_DB_FILENAME_CHARS = frozenset('<>:"/\\|?*')
_PORTABLE_PATH_FIELDS = (
    "current_db_path",
    "custom_rules_path",
    "default_import_dir",
    "default_export_dir",
)


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller frozen bundle."""
    return bool(getattr(sys, "frozen", False))


def get_app_base_dir() -> Path:
    """Return the application base directory.

    When packaged with PyInstaller, returns the directory containing the
    executable. In source/development mode, returns the repository root.
    """
    if is_frozen():
        return Path(sys.executable).resolve().parent
    # src/core/config.py -> repo root is two levels above src/
    return Path(__file__).resolve().parent.parent.parent


def get_resource_path(relative_path: str | Path) -> Path:
    """Resolve a bundled resource path in both frozen and source modes."""
    rel = Path(relative_path)
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidate = Path(meipass) / rel
            if candidate.exists():
                return candidate
        return get_app_base_dir() / rel
    return get_app_base_dir() / rel


def get_user_data_dir(app_dir_name: str = APP_DIR_NAME) -> Path:
    """Return a writable per-user data directory for configs, rules, and databases.

    Supports portable mode if a ``portable.flag`` file exists next to the
    frozen executable; otherwise uses ``%APPDATA%`` on Windows or
    ``~/.local/share`` on POSIX platforms.
    """
    base_dir = get_app_base_dir()
    if is_frozen() and (base_dir / "portable.flag").exists():
        data_dir = base_dir / "user_data"
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir

    if os.name == "nt":
        appdata = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if appdata:
            data_dir = Path(appdata) / app_dir_name
        else:
            data_dir = Path.home() / "AppData" / "Roaming" / app_dir_name
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        if xdg:
            data_dir = Path(xdg) / app_dir_name
        else:
            data_dir = Path.home() / ".local" / "share" / app_dir_name

    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_default_config_path(data_dir: Optional[Path] = None) -> Path:
    """Return the default ``config.json`` path."""
    root = Path(data_dir) if data_dir is not None else get_user_data_dir()
    return root / "config.json"


def get_default_db_path(data_dir: Optional[Path] = None) -> Path:
    """Return the default SQLite database file path."""
    root = Path(data_dir) if data_dir is not None else get_user_data_dir()
    db_dir = root / "databases"
    db_dir.mkdir(parents=True, exist_ok=True)
    return db_dir / "default.db"


def get_default_rules_path(data_dir: Optional[Path] = None) -> Path:
    """Return the default custom rules JSON file path."""
    root = Path(data_dir) if data_dir is not None else get_user_data_dir()
    root.mkdir(parents=True, exist_ok=True)
    return root / "custom_rules.json"


def normalize_extension(ext: str) -> str:
    """Normalize a file extension to lowercase with a leading dot."""
    cleaned = ext.strip().lower()
    if not cleaned:
        return ""
    if not cleaned.startswith("."):
        cleaned = f".{cleaned}"
    return cleaned


def _safe_int(
    value: Any,
    default: int,
    *,
    min_val: Optional[int] = None,
    max_val: Optional[int] = None,
) -> int:
    """Safely parse an integer field, rejecting booleans and non-finite values."""
    if value is None or isinstance(value, bool):
        parsed = default
    elif isinstance(value, float) and not math.isfinite(value):
        parsed = default
    else:
        try:
            parsed = int(value)
        except (TypeError, ValueError, OverflowError):
            parsed = default
    if min_val is not None and parsed < min_val:
        parsed = min_val
    if max_val is not None and parsed > max_val:
        parsed = max_val
    return parsed


def _safe_opt_int(value: Any) -> Optional[int]:
    """Safely parse an optional integer (rejects bools, non-finite, and non-int types)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, int):
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def _safe_bool(value: Any, default: bool) -> bool:
    """Safely parse a boolean field with sensible string/numeric handling."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and not math.isfinite(value):
        return default
    if isinstance(value, (int, float)):
        try:
            return bool(value)
        except (TypeError, ValueError, OverflowError):
            return default
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
    return default


def _safe_str(value: Any, default: str = "") -> str:
    if isinstance(value, str):
        return value.strip()
    return default


def _safe_str_list(value: Any) -> List[str]:
    """Parse a JSON list of non-empty stripped strings, preserving first-seen order."""
    if not isinstance(value, list):
        return []
    result: List[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


@dataclass
class TableLayoutState:
    """Persistent per-table column visibility, visual order, widths, and sort state."""

    visible_cols: List[str] = field(default_factory=list)
    column_order: List[str] = field(default_factory=list)
    column_widths: Dict[str, int] = field(default_factory=dict)
    sort_col: str = ""
    sort_desc: bool = False
    known_cols: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize layout state to a plain JSON-compatible dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "TableLayoutState":
        """Create a ``TableLayoutState`` with per-field fault tolerance."""
        if not isinstance(data, dict):
            return cls()

        raw_widths = data.get("column_widths")
        widths: Dict[str, int] = {}
        if isinstance(raw_widths, dict):
            for raw_key, raw_val in raw_widths.items():
                if not isinstance(raw_key, str):
                    continue
                key = raw_key.strip()
                if not key or raw_val is None or isinstance(raw_val, bool):
                    continue
                if isinstance(raw_val, float) and not math.isfinite(raw_val):
                    continue
                try:
                    width = int(raw_val)
                except (TypeError, ValueError, OverflowError):
                    continue
                widths[key] = max(_TABLE_COL_MIN_WIDTH, min(_TABLE_COL_MAX_WIDTH, width))

        return cls(
            visible_cols=_safe_str_list(data.get("visible_cols")),
            column_order=_safe_str_list(data.get("column_order")),
            column_widths=widths,
            sort_col=_safe_str(data.get("sort_col"), ""),
            sort_desc=_safe_bool(data.get("sort_desc"), False),
            known_cols=_safe_str_list(data.get("known_cols")),
        )


@dataclass
class WindowGeometry:
    """Stored desktop window dimensions and position."""

    width: int = 1280
    height: int = 800
    x: Optional[int] = None
    y: Optional[int] = None
    maximized: bool = False
    qt_geometry_b64: str = ""

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "WindowGeometry":
        if not isinstance(data, dict):
            return cls()
        raw_b64 = data.get("qt_geometry_b64")
        return cls(
            width=_safe_int(data.get("width"), 1280, min_val=640),
            height=_safe_int(data.get("height"), 800, min_val=480),
            x=_safe_opt_int(data.get("x")),
            y=_safe_opt_int(data.get("y")),
            maximized=_safe_bool(data.get("maximized"), False),
            qt_geometry_b64=raw_b64 if isinstance(raw_b64, str) else "",
        )


@dataclass
class AppConfig:
    """Persistent application settings."""

    current_db_path: str = ""
    recent_db_paths: List[str] = field(default_factory=list)
    max_recent_dbs: int = 10
    theme: str = "light"
    ui_preset: str = "linear"
    table_density: str = "comfortable"
    ignore_companion_files: bool = True
    companion_extensions: List[str] = field(
        default_factory=lambda: list(DEFAULT_COMPANION_EXTENSIONS)
    )
    custom_rules_path: str = ""
    auto_backup: bool = True
    backup_keep_count: int = 5
    default_dedup_strategy: str = "keep_highest_tag_score"
    default_import_dir: str = ""
    default_export_dir: str = ""
    window_geometry: WindowGeometry = field(default_factory=WindowGeometry)
    table_layouts: Dict[str, TableLayoutState] = field(default_factory=dict)
    db_display_names: Dict[str, str] = field(default_factory=dict)
    splitter_states: Dict[str, List[int]] = field(default_factory=dict)
    duplicates_view_mode: str = "flat"
    show_advanced_fields: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """Serialize configuration to a plain JSON-compatible dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AppConfig":
        """Create an ``AppConfig`` from a parsed JSON dictionary with per-field fallbacks."""
        if not isinstance(data, dict):
            return cls()

        raw_theme = _safe_str(data.get("theme"), "light").lower()
        theme = raw_theme if raw_theme in _VALID_THEMES else "light"

        raw_preset = _safe_str(data.get("ui_preset"), "linear").lower()
        ui_preset = raw_preset if raw_preset in _VALID_UI_PRESETS else "linear"

        raw_density = _safe_str(data.get("table_density"), "comfortable").lower()
        table_density = raw_density if raw_density in _VALID_TABLE_DENSITIES else "comfortable"

        raw_exts = data.get("companion_extensions")
        if isinstance(raw_exts, list):
            normalized_exts: List[str] = []
            seen: set[str] = set()
            for item in raw_exts:
                if not isinstance(item, str):
                    continue
                ext = normalize_extension(item)
                if ext and ext not in seen:
                    seen.add(ext)
                    normalized_exts.append(ext)
        else:
            normalized_exts = list(DEFAULT_COMPANION_EXTENSIONS)

        raw_recent = data.get("recent_db_paths")
        recent: List[str] = []
        if isinstance(raw_recent, list):
            seen_paths: set[str] = set()
            for item in raw_recent:
                if not isinstance(item, str):
                    continue
                path_str = item.strip()
                if path_str and path_str not in seen_paths:
                    seen_paths.add(path_str)
                    recent.append(path_str)

        max_recent = _safe_int(data.get("max_recent_dbs"), 10, min_val=1, max_val=50)
        backup_keep = _safe_int(data.get("backup_keep_count"), 5, min_val=1, max_val=50)

        raw_strategy = _safe_str(
            data.get("default_dedup_strategy"), "keep_highest_tag_score"
        )
        strategy = (
            raw_strategy
            if raw_strategy in _VALID_DEDUP_STRATEGIES
            else "keep_highest_tag_score"
        )

        raw_layouts = data.get("table_layouts")
        table_layouts: Dict[str, TableLayoutState] = {}
        if isinstance(raw_layouts, dict):
            for raw_tid, raw_state in raw_layouts.items():
                if not isinstance(raw_tid, str) or not isinstance(raw_state, dict):
                    continue
                tid = raw_tid.strip()
                if tid:
                    table_layouts[tid] = TableLayoutState.from_dict(raw_state)

        raw_display_names = data.get("db_display_names")
        db_display_names: Dict[str, str] = {}
        if isinstance(raw_display_names, dict):
            for raw_path, raw_alias in raw_display_names.items():
                if not isinstance(raw_path, str) or not isinstance(raw_alias, str):
                    continue
                p_key = raw_path.strip()
                alias = raw_alias.strip()[:120]
                if p_key and alias:
                    db_display_names[p_key] = alias

        raw_splitters = data.get("splitter_states")
        splitter_states: Dict[str, List[int]] = {}
        if isinstance(raw_splitters, dict):
            for raw_skey, raw_sizes in raw_splitters.items():
                if not isinstance(raw_skey, str) or not isinstance(raw_sizes, list):
                    continue
                skey = raw_skey.strip()
                if not skey:
                    continue
                parsed_sizes: List[int] = []
                for item in raw_sizes[:16]:
                    if item is None or isinstance(item, bool):
                        continue
                    if isinstance(item, float) and not math.isfinite(item):
                        continue
                    try:
                        val = int(item)
                    except (TypeError, ValueError, OverflowError):
                        continue
                    parsed_sizes.append(max(0, min(20000, val)))
                if len(parsed_sizes) >= 2:
                    splitter_states[skey] = parsed_sizes

        raw_dup_mode = _safe_str(data.get("duplicates_view_mode"), "flat").lower()
        dup_mode = (
            raw_dup_mode if raw_dup_mode in _VALID_DUPLICATES_VIEW_MODES else "flat"
        )

        return cls(
            current_db_path=_safe_str(data.get("current_db_path"), ""),
            recent_db_paths=recent[:max_recent],
            max_recent_dbs=max_recent,
            theme=theme,
            ui_preset=ui_preset,
            table_density=table_density,
            ignore_companion_files=_safe_bool(data.get("ignore_companion_files"), True),
            companion_extensions=normalized_exts,
            custom_rules_path=_safe_str(data.get("custom_rules_path"), ""),
            auto_backup=_safe_bool(data.get("auto_backup"), True),
            backup_keep_count=backup_keep,
            default_dedup_strategy=strategy,
            default_import_dir=_safe_str(data.get("default_import_dir"), ""),
            default_export_dir=_safe_str(data.get("default_export_dir"), ""),
            window_geometry=WindowGeometry.from_dict(data.get("window_geometry")),
            table_layouts=table_layouts,
            db_display_names=db_display_names,
            splitter_states=splitter_states,
            duplicates_view_mode=dup_mode,
            show_advanced_fields=_safe_bool(data.get("show_advanced_fields"), False),
        )


class ConfigManager:
    """Loads, updates, and atomically persists ``AppConfig`` as JSON."""

    def __init__(
        self,
        config_path: Optional[str | Path] = None,
        data_dir: Optional[str | Path] = None,
    ) -> None:
        if data_dir is not None:
            self._data_dir = Path(data_dir).expanduser().resolve()
            self._data_dir.mkdir(parents=True, exist_ok=True)
            self.config_path = (
                Path(config_path).expanduser().resolve()
                if config_path is not None
                else get_default_config_path(self._data_dir)
            )
        elif config_path is not None:
            self.config_path = Path(config_path).expanduser().resolve()
            self._data_dir = self.config_path.parent
            self._data_dir.mkdir(parents=True, exist_ok=True)
        else:
            self._data_dir = get_user_data_dir().resolve()
            self._data_dir.mkdir(parents=True, exist_ok=True)
            self.config_path = get_default_config_path(self._data_dir)

        self.config: AppConfig = self.load()

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    def is_portable(self) -> bool:
        """Return True if running in portable mode (``portable.flag`` present)."""
        if is_frozen() and (get_app_base_dir() / "portable.flag").exists():
            return True
        if (self._data_dir / "portable.flag").exists():
            return True
        if (self._data_dir.parent / "portable.flag").exists():
            return True
        return False

    def _resolve_stored_path(self, raw_path: str) -> str:
        """Resolve a stored path (converting relative paths against ``self._data_dir``)."""
        cleaned = str(raw_path or "").strip()
        if not cleaned or cleaned == ":memory:":
            return cleaned
        p = Path(cleaned)
        if not p.is_absolute():
            return str((self._data_dir / p).resolve())
        return cleaned

    def _to_portable_path(self, raw_path: str) -> str:
        """Convert paths inside ``self._data_dir`` to POSIX relative paths in portable mode."""
        cleaned = str(raw_path or "").strip()
        if not cleaned or cleaned == ":memory:" or not self.is_portable():
            return cleaned
        try:
            resolved = Path(cleaned).resolve()
            rel = resolved.relative_to(self._data_dir)
            return rel.as_posix()
        except (ValueError, OSError):
            return cleaned

    def _resolve_config_paths(self, cfg: AppConfig) -> AppConfig:
        for attr in _PORTABLE_PATH_FIELDS:
            val = getattr(cfg, attr, "")
            if val:
                setattr(cfg, attr, self._resolve_stored_path(val))
        if cfg.recent_db_paths:
            resolved_recent: List[str] = []
            seen: set[str] = set()
            for item in cfg.recent_db_paths:
                rp = self._resolve_stored_path(item)
                norm = os.path.normcase(rp)
                if rp and norm not in seen:
                    seen.add(norm)
                    resolved_recent.append(rp)
            cfg.recent_db_paths = resolved_recent[: cfg.max_recent_dbs]
        if cfg.db_display_names:
            resolved_names: Dict[str, str] = {}
            norm_to_key: Dict[str, str] = {}
            for raw_key, alias in cfg.db_display_names.items():
                rk = self._normalize_db_key(self._resolve_stored_path(raw_key))
                cleaned_alias = str(alias or "").strip()
                if not rk or rk == ":memory:" or not cleaned_alias:
                    continue
                norm = os.path.normcase(rk)
                if norm in norm_to_key:
                    resolved_names.pop(norm_to_key[norm], None)
                norm_to_key[norm] = rk
                resolved_names[rk] = cleaned_alias
            cfg.db_display_names = resolved_names
        return cfg

    def _apply_default_paths(self, cfg: AppConfig) -> AppConfig:
        if not cfg.current_db_path:
            cfg.current_db_path = str(get_default_db_path(self._data_dir))
        if not cfg.custom_rules_path:
            cfg.custom_rules_path = str(get_default_rules_path(self._data_dir))
        return cfg

    def load(self) -> AppConfig:
        """Load configuration from disk, recovering gracefully on corruption."""
        if not self.config_path.exists():
            cfg = self._apply_default_paths(AppConfig())
            self.config = cfg
            return cfg

        try:
            raw_text = self.config_path.read_text(encoding="utf-8")
            parsed = json.loads(raw_text)
        except json.JSONDecodeError:
            # Quarantine syntactically corrupt JSON for troubleshooting and fall back to defaults.
            corrupt_path = self.config_path.with_suffix(".corrupt.json")
            try:
                if self.config_path.exists():
                    os.replace(self.config_path, corrupt_path)
            except OSError:
                pass
            cfg = self._apply_default_paths(AppConfig())
            self.config = cfg
            return cfg
        except OSError:
            # Transient read/permission error: do not destroy config file on disk.
            cfg = self._apply_default_paths(AppConfig())
            self.config = cfg
            return cfg

        cfg = AppConfig.from_dict(parsed)
        cfg = self._resolve_config_paths(cfg)
        cfg = self._apply_default_paths(cfg)
        self.config = cfg
        return cfg

    def save(self, config: Optional[AppConfig] = None) -> Path:
        """Atomically persist the configuration to disk using a unique temp file + fsync."""
        if config is not None:
            self.config = config
        self._apply_default_paths(self.config)
        self.config_path.parent.mkdir(parents=True, exist_ok=True)

        data = self.config.to_dict()
        if self.is_portable():
            for attr in _PORTABLE_PATH_FIELDS:
                if data.get(attr):
                    data[attr] = self._to_portable_path(str(data[attr]))
            if isinstance(data.get("recent_db_paths"), list):
                data["recent_db_paths"] = [
                    self._to_portable_path(str(p)) for p in data["recent_db_paths"]
                ]
            if isinstance(data.get("db_display_names"), dict):
                data["db_display_names"] = {
                    self._to_portable_path(str(k)): v
                    for k, v in data["db_display_names"].items()
                }

        payload = json.dumps(data, ensure_ascii=False, indent=2)
        tmp_path: Optional[Path] = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(self.config_path.parent),
                prefix=f".{self.config_path.stem}_",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(payload)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, self.config_path)
        except Exception:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise
        return self.config_path

    def add_recent_db(self, db_path: str | Path, set_current: bool = True) -> List[str]:
        """Record a database path at the front of the recent list."""
        resolved = str(Path(db_path).resolve())
        norm_target = os.path.normcase(resolved)
        updated = [
            p for p in self.config.recent_db_paths if os.path.normcase(p) != norm_target
        ]
        updated.insert(0, resolved)
        self.config.recent_db_paths = updated[: self.config.max_recent_dbs]
        if set_current:
            self.config.current_db_path = resolved
        return list(self.config.recent_db_paths)

    def remove_recent_db(self, db_path: str | Path) -> List[str]:
        """Remove a database path from the recent list."""
        resolved = str(Path(db_path).resolve())
        norm_target = os.path.normcase(resolved)
        self.config.recent_db_paths = [
            p for p in self.config.recent_db_paths if os.path.normcase(p) != norm_target
        ]
        return list(self.config.recent_db_paths)

    def get_recent_dbs(self, existing_only: bool = False) -> List[str]:
        """Return recent database paths, optionally filtering out missing files."""
        if not existing_only:
            return list(self.config.recent_db_paths)
        return [p for p in self.config.recent_db_paths if Path(p).is_file()]

    def set_companion_extensions(self, extensions: Sequence[str]) -> List[str]:
        """Replace companion extensions with a deduplicated normalized list."""
        result: List[str] = []
        seen = set()
        for raw in extensions:
            ext = normalize_extension(raw)
            if ext and ext not in seen:
                seen.add(ext)
                result.append(ext)
        self.config.companion_extensions = result
        return list(result)

    def get_companion_extension_set(self) -> set[str]:
        """Return companion extensions as a lowercase set for fast lookup."""
        if not self.config.ignore_companion_files:
            return set()
        return {
            normalize_extension(ext)
            for ext in self.config.companion_extensions
            if normalize_extension(ext)
        }

    def update_window_geometry(
        self,
        *,
        width: Optional[int] = None,
        height: Optional[int] = None,
        x: Optional[int] = None,
        y: Optional[int] = None,
        maximized: Optional[bool] = None,
        qt_geometry_b64: Optional[str] = None,
    ) -> WindowGeometry:
        """Update stored window geometry fields."""
        geom = self.config.window_geometry
        if width is not None:
            geom.width = max(640, int(width))
        if height is not None:
            geom.height = max(480, int(height))
        if x is not None:
            geom.x = int(x)
        if y is not None:
            geom.y = int(y)
        if maximized is not None:
            geom.maximized = bool(maximized)
        if qt_geometry_b64 is not None:
            geom.qt_geometry_b64 = qt_geometry_b64
        return geom

    def get_table_layout(self, table_id: str) -> Optional[TableLayoutState]:
        """Return stored layout state for ``table_id``, if any."""
        return self.config.table_layouts.get(table_id)

    def set_table_layout(self, table_id: str, state: TableLayoutState) -> None:
        """Store or overwrite the layout state for ``table_id`` in memory."""
        tid = (table_id or "").strip()
        if tid:
            self.config.table_layouts[tid] = state

    def reset_table_layouts(
        self,
        table_id: Optional[str] = None,
        *,
        save: bool = False,
    ) -> None:
        """Clear persisted table layouts (for one table or all tables)."""
        if table_id is None:
            self.config.table_layouts.clear()
        else:
            self.config.table_layouts.pop(table_id, None)
        if save:
            self.save()

    @staticmethod
    def _normalize_db_key(path: str | Path) -> str:
        raw = str(path or "").strip()
        if not raw or raw == ":memory:":
            return raw
        try:
            return str(Path(raw).expanduser().resolve())
        except OSError:
            return raw

    @staticmethod
    def _strip_single_db_suffix(name: str) -> str:
        cleaned = str(name or "").strip()
        low = cleaned.lower()
        for ext in _DB_FILE_SUFFIXES:
            if low.endswith(ext):
                return cleaned[: -len(ext)]
        return cleaned

    def get_managed_db_dir(self) -> Path:
        """Return the managed databases directory (``<data_dir>/databases``)."""
        return (self._data_dir / "databases").resolve()

    def is_managed_db_path(self, path: str | Path) -> bool:
        """Return True if ``path`` resides directly inside ``get_managed_db_dir()``."""
        raw = str(path or "").strip()
        if not raw or raw == ":memory:" or raw.startswith(("\\\\", "//")):
            return False
        try:
            resolved = Path(raw).expanduser().resolve()
        except OSError:
            return False
        if str(resolved).startswith(("\\\\", "//")):
            return False
        return os.path.normcase(str(resolved.parent)) == os.path.normcase(
            str(self.get_managed_db_dir())
        )

    def get_db_display_name(self, path: str | Path) -> str:
        """Return the human-facing display name for a database path."""
        raw = str(path or "").strip()
        if not raw:
            return ""
        if raw == ":memory:":
            return "内存数据库"
        resolved = self._normalize_db_key(raw)
        target_norm = os.path.normcase(resolved)
        for stored_key, alias in self.config.db_display_names.items():
            if os.path.normcase(self._normalize_db_key(stored_key)) == target_norm:
                cleaned = str(alias or "").strip()
                if cleaned:
                    return cleaned
        p = Path(resolved)
        if p.name.lower() == "default.db":
            return "默认总库"
        if p.suffix.lower() in _DB_FILE_SUFFIXES and p.stem:
            return p.stem
        return p.name or raw

    def set_db_display_name(self, path: str | Path, name: Optional[str]) -> None:
        """Set or clear a custom display alias for ``path`` using normcase matching."""
        resolved = self._normalize_db_key(path)
        if not resolved or resolved == ":memory:":
            return
        target_norm = os.path.normcase(resolved)
        to_remove = [
            k
            for k in self.config.db_display_names
            if os.path.normcase(self._normalize_db_key(k)) == target_norm
        ]
        for k in to_remove:
            self.config.db_display_names.pop(k, None)
        cleaned = str(name or "").strip()
        if cleaned:
            self.config.db_display_names[resolved] = cleaned[:120]

    def update_db_path_references(
        self,
        old_path: str | Path,
        new_path: str | Path,
        new_display_name: Optional[str] = None,
    ) -> None:
        """Update ``current_db_path``, ``recent_db_paths`` (preserving order), and aliases."""
        old_res = self._normalize_db_key(old_path)
        new_res = self._normalize_db_key(new_path)
        if not old_res or not new_res:
            return
        old_norm = os.path.normcase(old_res)

        if self.config.current_db_path:
            cur_norm = os.path.normcase(self._normalize_db_key(self.config.current_db_path))
            if cur_norm == old_norm:
                self.config.current_db_path = new_res

        updated_recent: List[str] = []
        seen_norms: set[str] = set()
        for item in self.config.recent_db_paths:
            item_norm = os.path.normcase(self._normalize_db_key(item))
            candidate = new_res if item_norm == old_norm else item
            cand_norm = os.path.normcase(self._normalize_db_key(candidate))
            if cand_norm not in seen_norms:
                seen_norms.add(cand_norm)
                updated_recent.append(candidate)
        self.config.recent_db_paths = updated_recent[: self.config.max_recent_dbs]

        # Extract and clear any existing alias for old_path (and stale target alias)
        old_alias: Optional[str] = None
        for k in list(self.config.db_display_names.keys()):
            if os.path.normcase(self._normalize_db_key(k)) == old_norm:
                val = self.config.db_display_names.pop(k, "").strip()
                if val:
                    old_alias = val

        if new_display_name is None:
            if old_alias:
                self.set_db_display_name(new_res, old_alias)
        else:
            self.set_db_display_name(new_res, new_display_name)

    @classmethod
    def sanitize_db_filename(cls, name: str) -> str:
        """Derive a Windows-safe database filename stem from user input."""
        stem = cls._strip_single_db_suffix(name)
        cleaned = "".join(
            "_" if (ord(ch) < 32 or ch in _INVALID_DB_FILENAME_CHARS) else ch
            for ch in stem
        )
        cleaned = cleaned.strip().rstrip(". ")
        if not cleaned or cleaned in (".", ".."):
            return ""
        if cleaned.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_RESERVED_NAMES:
            cleaned = f"db_{cleaned}"
        return cleaned[:120].rstrip(". ")

    @classmethod
    def validate_db_filename(cls, name: str) -> tuple[bool, str]:
        """Validate a user-supplied database name for Windows-safe filename creation."""
        raw = str(name or "").strip()
        if not raw:
            return False, "名称不能为空"
        stem = cls._strip_single_db_suffix(raw)
        if not stem:
            return False, "名称不能为空"
        if stem in (".", "..") or stem.endswith((".", " ")):
            return False, "名称不能以句点或空格结尾"
        if len(stem) > 120:
            return False, "名称长度不能超过 120 个字符"
        if any(ord(ch) < 32 or ch in _INVALID_DB_FILENAME_CHARS for ch in stem):
            return False, '名称不能包含 <>:"/\\|?* 或控制字符'
        if stem.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_RESERVED_NAMES:
            return False, "名称不能使用系统保留名称"
        return True, ""

    def get_splitter_sizes(self, key: str) -> Optional[List[int]]:
        """Return persisted splitter sizes for ``key``, if available."""
        skey = (key or "").strip()
        if not skey:
            return None
        sizes = self.config.splitter_states.get(skey)
        return list(sizes) if sizes and len(sizes) >= 2 else None

    def set_splitter_sizes(self, key: str, sizes: Sequence[int]) -> None:
        """Persist clamped splitter pane sizes for ``key`` in memory."""
        skey = (key or "").strip()
        if not skey:
            return
        cleaned: List[int] = []
        for item in list(sizes)[:16]:
            if item is None or isinstance(item, bool):
                continue
            if isinstance(item, float) and not math.isfinite(item):
                continue
            try:
                val = int(item)
            except (TypeError, ValueError, OverflowError):
                continue
            cleaned.append(max(0, min(20000, val)))
        if len(cleaned) >= 2:
            self.config.splitter_states[skey] = cleaned
        else:
            self.config.splitter_states.pop(skey, None)

    def reset_to_defaults(self) -> AppConfig:
        """Reset settings to factory defaults while keeping data_dir paths."""
        self.config = self._apply_default_paths(AppConfig())
        return self.config
