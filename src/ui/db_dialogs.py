"""Minimalist dialogs for creating and renaming SQLite databases."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.core.config import ConfigManager
from src.ui.theme import get_palette


def _detect_theme(widget: Optional[QWidget] = None) -> str:
    cur = widget
    while cur is not None:
        theme = getattr(getattr(getattr(cur, "ctx", None), "config", None), "theme", None)
        if theme in ("light", "dark"):
            return str(theme)
        cur = cur.parentWidget()
    app = QApplication.instance()
    proxy = getattr(app, "_app_proxy_style", None) if app is not None else None
    if proxy is not None and callable(getattr(proxy, "theme", None)):
        t = proxy.theme()
        if t in ("light", "dark"):
            return str(t)
    return "light"


def _db_target_exists(target: Path) -> bool:
    return any(Path(f"{target}{sfx}").exists() for sfx in ("", "-wal", "-shm"))


class CreateDatabaseDialog(QDialog):
    """Minimalist dialog to name and choose a location for a new database."""

    def __init__(
        self,
        config_manager: ConfigManager,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._config_manager = config_manager
        self._theme = _detect_theme(parent)
        self._custom_path: Optional[Path] = None
        self._selected_path: Optional[Path] = None
        self._selected_display_name: str = ""

        self.setWindowTitle("新建数据库")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)

        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("输入数据库名称")
        self._name_edit.textChanged.connect(self._on_name_changed)
        self._name_edit.returnPressed.connect(self._on_accept)
        form.addRow("名称", self._name_edit)

        loc_row = QHBoxLayout()
        loc_row.setContentsMargins(0, 0, 0, 0)
        loc_row.setSpacing(8)
        self._path_label = QLabel()
        self._path_label.setWordWrap(False)
        self._path_label.setProperty("role", "subtitle")
        self._path_label.setMinimumWidth(0)
        loc_row.addWidget(self._path_label, 1)

        self._browse_btn = QPushButton("选择其他位置...")
        self._browse_btn.clicked.connect(self._on_choose_location)
        loc_row.addWidget(self._browse_btn, 0)
        form.addRow("位置", loc_row)
        layout.addLayout(form)

        danger = get_palette(self._theme)["danger"]
        self._error_label = QLabel()
        self._error_label.setWordWrap(True)
        self._error_label.setStyleSheet(f"color: {danger}; font-size: 12px;")
        self._error_label.setVisible(False)
        layout.addWidget(self._error_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.clicked.connect(self.reject)
        self._create_btn = QPushButton("创建")
        self._create_btn.setProperty("variant", "primary")
        self._create_btn.setDefault(True)
        self._create_btn.clicked.connect(self._on_accept)
        btn_row.addWidget(self._cancel_btn)
        btn_row.addWidget(self._create_btn)
        layout.addLayout(btn_row)

        self._update_preview()
        self._name_edit.setFocus()

    @property
    def db_path(self) -> Path:
        return self._selected_path if self._selected_path is not None else self._compute_target_path()

    @property
    def display_name(self) -> str:
        return self._selected_display_name or self._name_edit.text().strip()

    def _compute_target_path(self) -> Path:
        if self._custom_path is not None:
            return self._custom_path
        safe_stem = self._config_manager.sanitize_db_filename(self._name_edit.text()) or "database"
        return (self._config_manager.get_managed_db_dir() / f"{safe_stem}.db").resolve()

    def _update_preview(self) -> None:
        full_text = str(self._compute_target_path())
        self._path_label.setToolTip(full_text)
        avail_w = max(self._path_label.width(), 280)
        fm = QFontMetrics(self._path_label.font())
        self._path_label.setText(fm.elidedText(full_text, Qt.TextElideMode.ElideMiddle, avail_w))

    def _set_error(self, message: str) -> None:
        cleaned = message.strip()
        self._error_label.setText(cleaned)
        self._error_label.setVisible(bool(cleaned))

    def _on_name_changed(self, _text: str) -> None:
        self._set_error("")
        self._update_preview()

    def _on_choose_location(self) -> None:
        initial = str(self._compute_target_path())
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "选择数据库位置",
            initial,
            "SQLite 数据库 (*.db *.sqlite *.sqlite3)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not chosen:
            return
        target = Path(chosen).expanduser()
        if not target.suffix:
            target = target.with_suffix(".db")
        self._custom_path = target.resolve()
        if not self._name_edit.text().strip():
            self._name_edit.setText(self._custom_path.stem)
        self._set_error("")
        self._update_preview()

    def _on_accept(self) -> None:
        raw_name = self._name_edit.text().strip()
        if not raw_name:
            self._set_error("请输入数据库名称")
            self._name_edit.setFocus()
            return

        if self._custom_path is None:
            ok, err = self._config_manager.validate_db_filename(raw_name)
            if not ok:
                self._set_error(err)
                self._name_edit.setFocus()
                return

        target = self._compute_target_path()
        if _db_target_exists(target):
            self._set_error("目标位置已存在同名数据库")
            self._name_edit.setFocus()
            return

        self._selected_path = target
        if self._custom_path is None:
            self._selected_display_name = self._config_manager._strip_single_db_suffix(raw_name)
        else:
            self._selected_display_name = raw_name
        self.accept()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_preview()


class RenameDatabaseDialog(QDialog):
    """Minimalist dialog to rename the active database or its display name."""

    def __init__(
        self,
        current_name: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._theme = _detect_theme(parent)
        self.setWindowTitle("重命名数据库")
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)
        self._name_edit = QLineEdit(str(current_name or "").strip())
        self._name_edit.setPlaceholderText("输入数据库名称")
        self._name_edit.textChanged.connect(lambda _t: self._set_error(""))
        self._name_edit.returnPressed.connect(self._on_accept)
        form.addRow("名称", self._name_edit)
        layout.addLayout(form)

        danger = get_palette(self._theme)["danger"]
        self._error_label = QLabel()
        self._error_label.setWordWrap(True)
        self._error_label.setStyleSheet(f"color: {danger}; font-size: 12px;")
        self._error_label.setVisible(False)
        layout.addWidget(self._error_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.clicked.connect(self.reject)
        self._ok_btn = QPushButton("确定")
        self._ok_btn.setProperty("variant", "primary")
        self._ok_btn.setDefault(True)
        self._ok_btn.clicked.connect(self._on_accept)
        btn_row.addWidget(self._cancel_btn)
        btn_row.addWidget(self._ok_btn)
        layout.addLayout(btn_row)

        self._name_edit.selectAll()
        self._name_edit.setFocus()

    @property
    def new_name(self) -> str:
        return self._name_edit.text().strip()

    def _set_error(self, message: str) -> None:
        cleaned = message.strip()
        self._error_label.setText(cleaned)
        self._error_label.setVisible(bool(cleaned))

    def _on_accept(self) -> None:
        if not self.new_name:
            self._set_error("请输入数据库名称")
            self._name_edit.setFocus()
            return
        self.accept()
