"""Shared application state and signal hub for 数据查重程序."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

from src.core.config import ConfigManager, normalize_extension
from src.core.database import DatabaseRepository
from src.core.parser import CodeParser
from src.core.rules import RuleRegistry


class AppContext(QObject):
    """Central service container shared across all views."""

    data_changed = Signal()
    db_about_to_switch = Signal()
    db_switched = Signal(str)
    db_renamed = Signal(str)
    rules_changed = Signal()
    settings_changed = Signal()
    table_layouts_reset = Signal()
    theme_changed = Signal(str)
    appearance_changed = Signal()
    toast_requested = Signal(str, str)  # (message, level)
    status_message = Signal(str)

    def __init__(
        self,
        config_manager: Optional[ConfigManager] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.config_manager = config_manager or ConfigManager()
        cfg = self.config_manager.config
        self._closed = False
        self._pending_config_save = False
        self._appearance_save_timer: Optional[QTimer] = None

        # Ensure current DB is recorded in recent list
        db_path = Path(cfg.current_db_path)
        self.config_manager.add_recent_db(db_path, set_current=True)
        self.config_manager.save()

        self.db = DatabaseRepository(
            db_path,
            auto_backup=cfg.auto_backup,
            backup_keep_count=cfg.backup_keep_count,
        )
        self.rule_registry = RuleRegistry(cfg.custom_rules_path)
        self.parser = CodeParser(self.rule_registry)

    @property
    def config(self):
        return self.config_manager.config

    def notify(self, message: str, level: str = "info") -> None:
        self.toast_requested.emit(message, level)
        self.status_message.emit(message)

    def switch_database(self, db_path: str | Path) -> Path:
        target = Path(db_path).resolve()
        self.db_about_to_switch.emit()
        self.db.switch_database(target)
        self.config_manager.add_recent_db(target, set_current=True)
        self.config_manager.save()
        self.db_switched.emit(str(target))
        self.data_changed.emit()
        return target

    def get_db_display_name(self, db_path: Optional[str | Path] = None) -> str:
        """Return the display name for ``db_path`` (or the active database)."""
        target = self.db.db_path if db_path is None else db_path
        return self.config_manager.get_db_display_name(target)

    def create_database(
        self,
        db_path: str | Path,
        overwrite: bool = False,
        display_name: Optional[str] = None,
    ) -> Path:
        target = Path(db_path).resolve()
        self.db_about_to_switch.emit()
        self.db.create_database(target, overwrite=overwrite)
        self.config_manager.add_recent_db(target, set_current=True)
        if display_name is not None:
            cleaned = str(display_name).strip()
            self.config_manager.set_db_display_name(target, None)
            default_name = self.config_manager.get_db_display_name(target)
            if cleaned and cleaned != default_name:
                self.config_manager.set_db_display_name(target, cleaned)
        self.config_manager.save()
        self.db_switched.emit(str(target))
        self.data_changed.emit()
        return target

    def rename_database(
        self,
        new_name: str,
        db_path: Optional[str | Path] = None,
    ) -> tuple[Path | str, bool]:
        """Rename a managed active DB file on disk when safe, or update its display alias."""
        cleaned = str(new_name or "").strip()
        if not cleaned:
            raise ValueError("数据库名称不能为空")

        raw_target = self.db.db_path if db_path is None else str(db_path).strip()
        if raw_target == ":memory:":
            self.db_renamed.emit(":memory:")
            return (":memory:", False)

        raw_target_obj = Path(raw_target).expanduser()
        resolved_target = (
            raw_target_obj.parent.resolve() / raw_target_obj.name
            if raw_target_obj.name
            else raw_target_obj.resolve()
        )
        is_active = (not self.db.is_memory) and (
            os.path.normcase(str(Path(self.db.db_path).resolve()))
            == os.path.normcase(str(resolved_target))
        )

        candidate: Optional[Path] = None
        valid_name, _ = self.config_manager.validate_db_filename(cleaned)
        if is_active and valid_name and self.config_manager.is_managed_db_path(resolved_target):
            stem = self.config_manager._strip_single_db_suffix(cleaned)
            ext = (
                resolved_target.suffix
                if resolved_target.suffix.lower() in (".db", ".sqlite", ".sqlite3")
                else ".db"
            )
            # Keep requested filename casing (Path.resolve() on Windows folds to existing NTFS casing).
            maybe = resolved_target.parent / f"{stem}{ext}"
            same_norm = os.path.normcase(str(maybe)) == os.path.normcase(str(resolved_target))
            if same_norm:
                if str(maybe) != str(resolved_target):
                    candidate = maybe
            else:
                collision = any(
                    Path(f"{maybe}{sfx}").exists() for sfx in ("", "-wal", "-shm")
                )
                if not collision:
                    candidate = maybe

        if candidate is not None:
            self.db_about_to_switch.emit()
            final_path = self.db.rename_database_file(candidate)
            self.config_manager.update_db_path_references(
                resolved_target, final_path, new_display_name=""
            )
            self.config_manager.save()
            self.db_switched.emit(str(final_path))
            return (final_path, True)

        self.config_manager.set_db_display_name(resolved_target, None)
        default_name = self.config_manager.get_db_display_name(resolved_target)
        if cleaned != default_name:
            self.config_manager.set_db_display_name(resolved_target, cleaned)
        self.config_manager.save()
        self.db_renamed.emit(str(resolved_target))
        return (resolved_target, False)

    def save_rules(self) -> None:
        self.rule_registry.save_custom_rules(self.config.custom_rules_path)
        self.rules_changed.emit()

    _APPEARANCE_SAVE_DEBOUNCE_MS = 300

    def _schedule_or_save_config(self, *, defer_save: bool) -> None:
        if defer_save and QCoreApplication.instance() is not None and not self._closed:
            self._pending_config_save = True
            if self._appearance_save_timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.setInterval(self._APPEARANCE_SAVE_DEBOUNCE_MS)
                timer.timeout.connect(self.flush_deferred_config_save)
                self._appearance_save_timer = timer
            self._appearance_save_timer.start(self._APPEARANCE_SAVE_DEBOUNCE_MS)
            return
        if self._appearance_save_timer is not None and self._appearance_save_timer.isActive():
            self._appearance_save_timer.stop()
        self._pending_config_save = False
        self.config_manager.save()

    def flush_deferred_config_save(self) -> None:
        """Persist any pending debounced appearance config write immediately."""
        if self._appearance_save_timer is not None and self._appearance_save_timer.isActive():
            self._appearance_save_timer.stop()
        if not self._pending_config_save:
            return
        self._pending_config_save = False
        self.config_manager.save()

    def set_theme(self, theme: str, *, defer_save: bool = False) -> None:
        normalized = "dark" if theme == "dark" else "light"
        changed = self.config.theme != normalized
        if changed:
            self.config.theme = normalized
            self._schedule_or_save_config(defer_save=defer_save)
        self.theme_changed.emit(normalized)
        if changed:
            self.appearance_changed.emit()

    def set_ui_preset(self, preset: str, *, defer_save: bool = False) -> None:
        """Persist and broadcast UI preset changes (``linear`` | ``fluent``)."""
        normalized = "fluent" if str(preset).strip().lower() == "fluent" else "linear"
        if self.config.ui_preset != normalized:
            self.config.ui_preset = normalized
            self._schedule_or_save_config(defer_save=defer_save)
            self.appearance_changed.emit()

    def set_table_density(self, density: str, *, defer_save: bool = False) -> None:
        """Persist and broadcast table density changes (``comfortable`` | ``compact``)."""
        normalized = (
            "compact" if str(density).strip().lower() == "compact" else "comfortable"
        )
        if self.config.table_density != normalized:
            self.config.table_density = normalized
            self._schedule_or_save_config(defer_save=defer_save)
            self.appearance_changed.emit()

    def undo_batch(self, batch_id: int) -> int:
        """Delete all records belonging to ``batch_id`` and notify all views."""
        deleted = self.db.delete_by_batch(batch_id)
        self.data_changed.emit()
        return deleted

    def get_companion_extensions(self, respect_global_toggle: bool = True) -> set[str]:
        """Return configured companion extensions as a normalized lowercase set.

        When ``respect_global_toggle`` is True (default), returns an empty set if
        ``config.ignore_companion_files`` is False. Pass ``respect_global_toggle=False``
        when a view's local companion-filter checkbox is explicitly enabled.
        """
        if respect_global_toggle:
            return self.config_manager.get_companion_extension_set()
        return {
            normalize_extension(ext)
            for ext in self.config.companion_extensions
            if normalize_extension(ext)
        }

    def sync_db_backup_settings(self) -> None:
        """Apply current config backup preferences to the active DatabaseRepository."""
        self.db.auto_backup = bool(self.config.auto_backup)
        self.db.backup_keep_count = max(1, int(self.config.backup_keep_count))

    def reset_all_table_layouts(self) -> None:
        """Reset every persisted table layout to factory defaults and notify all views."""
        self.config_manager.reset_table_layouts()
        self.config_manager.save()
        self.table_layouts_reset.emit()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            try:
                from src.ui.table_header import TableHeaderManager

                TableHeaderManager.flush_all()
            except Exception:
                pass
            was_pending = self._pending_config_save
            self.flush_deferred_config_save()
            if self._appearance_save_timer is not None:
                self._appearance_save_timer.stop()
            if not was_pending:
                self.config_manager.save()
        finally:
            self.db.close()
