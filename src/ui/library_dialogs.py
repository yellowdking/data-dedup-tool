"""Dialogs and safe delete/trash helpers for LibraryView and DuplicatesView."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Optional, Sequence

from PySide6.QtCore import QFile, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.core.io_utils import is_safe_local_file_for_trash
from src.core.models import DataRecord, ImportBatch
from src.ui.app_context import AppContext
from src.ui.delegates import apply_slim_scrollbars
from src.ui.icons import get_icon
from src.ui.theme import get_palette
from src.ui.widgets import ScrollableDetailDialog, WorkerThread, format_file_size


def stop_worker_safely(worker: Optional[WorkerThread], timeout_ms: int = 3000) -> None:
    """Cancel and wait for a background ``WorkerThread`` without raising on deleted Qt wrappers."""
    if worker is not None:
        try:
            worker.safe_stop(timeout_ms)
        except RuntimeError:
            pass


def find_main_window(widget: QWidget) -> Optional[QWidget]:
    """Return the enclosing ``MainWindow`` if it exposes ``switch_view``."""
    win = widget.window()
    return win if (win is not None and callable(getattr(win, "switch_view", None))) else None


def open_local_folder_safely(full_path: str, ctx: AppContext) -> None:
    """Safely reveal a local file or directory, rejecting UNC/network paths and remote URIs."""
    raw = (full_path or "").strip()
    if not raw:
        ctx.notify("该记录未关联本地路径", "warning")
        return

    if raw.startswith("\\\\") or raw.startswith("//") or "://" in raw:
        ctx.notify("出于安全考虑，不支持直接打开网络共享或远程路径", "warning")
        return

    try:
        p = Path(raw)
        if str(p).startswith(("\\\\", "//")):
            ctx.notify("出于安全考虑，不支持直接打开网络共享路径", "warning")
            return
        if p.is_file():
            if os.name == "nt":
                subprocess.Popen(["explorer", f"/select,{os.path.normpath(str(p))}"])
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))
        elif p.is_dir():
            if os.name == "nt":
                os.startfile(os.path.normpath(str(p)))
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
        elif p.parent.is_dir():
            if os.name == "nt":
                os.startfile(os.path.normpath(str(p.parent)))
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))
        else:
            ctx.notify("未在本地磁盘找到该文件或目录", "warning")
    except OSError as exc:
        ctx.notify(f"无法打开目录：{exc}", "error")


def _split_code_prefix_number(code: str) -> tuple[str, str]:
    normalized = code.strip().upper()
    if not normalized:
        return "", ""
    if "-" in normalized:
        left, right = normalized.rsplit("-", 1)
        if left and right:
            return left, right
    m = re.match(r"^([A-Z]+)(\d+)$", normalized)
    return (m.group(1), m.group(2)) if m else (normalized, "")


def _parse_tags_input(raw: str) -> list[str]:
    tokens = re.split(r"[,，;/／|\s]+", raw.strip())
    return list(dict.fromkeys(t for tok in tokens if (t := tok.strip())))


def _detect_theme(parent: Optional[QWidget]) -> str:
    cur = parent
    while cur is not None:
        theme = getattr(getattr(getattr(cur, "ctx", None), "config", None), "theme", None)
        if theme in ("light", "dark"):
            return str(theme)
        cur = cur.parentWidget()
    return "light"


def collect_trashable_paths(records: Sequence[DataRecord]) -> list[str]:
    """Collect deduplicated verified local file paths for ``folder`` records."""
    paths: list[str] = []
    seen: set[str] = set()
    for rec in records:
        if rec.source_type != "folder":
            continue
        fp = (rec.full_path or "").strip()
        if not fp or fp in seen:
            continue
        if is_safe_local_file_for_trash(fp):
            seen.add(fp)
            paths.append(fp)
    return paths


def move_paths_to_trash(paths: Sequence[str]) -> tuple[int, list[str]]:
    """Move verified local files to OS Recycle Bin via ``QFile.moveToTrash()``."""
    moved = 0
    failed: list[str] = []
    for raw in paths:
        if not is_safe_local_file_for_trash(raw):
            failed.append(raw)
            continue
        qf = QFile(raw)
        if qf.moveToTrash():
            moved += 1
        else:
            failed.append(raw)
    return moved, failed


def format_delete_result_message(
    deleted_db: int,
    move_to_trash: bool,
    trashed: int,
    failed_paths: Sequence[str],
) -> tuple[str, str]:
    """Build concise user notification ``(message, level)`` after deletion."""
    if not move_to_trash:
        return f"已删除 {deleted_db} 条记录", "success"
    if not failed_paths:
        return f"已删除 {deleted_db} 条记录，移入回收站 {trashed} 个文件", "success"
    return (
        f"已删除 {deleted_db} 条记录，移入回收站 {trashed} 个文件，{len(failed_paths)} 个文件跳过或失败",
        "warning",
    )


class DeleteConfirmDialog(ScrollableDetailDialog):
    """Confirmation dialog with opt-in Recycle Bin checkbox for local folder files."""

    def __init__(
        self,
        *,
        title: str,
        summary: str,
        detail_text: str = "",
        confirm_label: str = "确认删除",
        trash_paths: Sequence[str] = (),
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(
            title=title,
            summary=summary,
            detail_text=detail_text,
            confirm_mode=True,
            confirm_label=confirm_label,
            danger=True,
            parent=parent,
        )
        self.trash_paths = list(trash_paths)
        self.trash_checkbox: Optional[QCheckBox] = None
        if self.trash_paths:
            chk = QCheckBox(f"同时移入回收站 ({len(self.trash_paths)} 个文件)", self)
            chk.setChecked(False)
            chk.setCursor(Qt.CursorShape.PointingHandCursor)
            lay = self.layout()
            if isinstance(lay, QVBoxLayout):
                lay.insertWidget(max(0, lay.count() - 1), chk)
            self.trash_checkbox = chk

    def should_move_to_trash(self) -> bool:
        return bool(self.trash_checkbox is not None and self.trash_checkbox.isChecked())


class RecordEditDialog(QDialog):
    """Modal dialog for inspecting record details and editing mutable metadata."""

    def __init__(
        self,
        record: DataRecord,
        parent: Optional[QWidget] = None,
        *,
        show_advanced_fields: bool = False,
    ) -> None:
        super().__init__(parent)
        self._orig = record
        self._theme = _detect_theme(parent)
        self._advanced_expanded = bool(show_advanced_fields or record.tags or record.part)
        self.setWindowTitle(f"记录详情 #{record.id or '-'}")
        self.resize(540, 420)
        p = get_palette(self._theme)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        meta_card = QFrame(self)
        meta_card.setProperty("card", True)
        meta_form = QFormLayout(meta_card)
        meta_form.setContentsMargins(14, 12, 14, 12)
        meta_form.setSpacing(6)

        def _ro(text: str) -> QLabel:
            lbl = QLabel(text or "-")
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lbl.setProperty("role", "subtitle")
            return lbl

        meta_form.addRow("文件名：", _ro(record.file_name or record.raw_text))
        if record.raw_text and record.raw_text != record.file_name:
            meta_form.addRow("原始文本：", _ro(record.raw_text))
        if record.full_path:
            meta_form.addRow("路径：", _ro(record.full_path))
        src_info = f"{record.source_name or '-'} · {format_file_size(record.file_size)}"
        meta_form.addRow("来源：", _ro(src_info))
        if show_advanced_fields and record.matched_rule:
            meta_form.addRow("匹配规则：", _ro(record.matched_rule))
        time_info = record.created_at[:19] if record.created_at else "-"
        if record.updated_at and record.updated_at != record.created_at:
            time_info += f" · 更新 {record.updated_at[:19]}"
        meta_form.addRow("时间：", _ro(time_info))
        root.addWidget(meta_card)

        edit_form = QFormLayout()
        edit_form.setSpacing(10)
        self._code_edit = QLineEdit(record.canonical_code)
        self._code_edit.setProperty("mono", True)
        self._code_edit.setPlaceholderText("ABC-123")
        edit_form.addRow("标准编码*：", self._code_edit)

        self._note_edit = QPlainTextEdit(record.note or "")
        self._note_edit.setPlaceholderText("备注...")
        self._note_edit.setMaximumHeight(82)
        apply_slim_scrollbars(self._note_edit, theme=self._theme)
        edit_form.addRow("备注：", self._note_edit)
        root.addLayout(edit_form)

        toggle_row = QHBoxLayout()
        toggle_row.setContentsMargins(0, 0, 0, 0)
        self._more_toggle_btn = QPushButton("更多属性", self)
        self._more_toggle_btn.setProperty("variant", "ghost")
        self._more_toggle_btn.setProperty("compact", True)
        self._more_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._more_toggle_btn.setIconSize(QSize(14, 14))
        self._more_toggle_btn.clicked.connect(self._toggle_advanced_section)
        toggle_row.addWidget(self._more_toggle_btn)
        toggle_row.addStretch(1)
        root.addLayout(toggle_row)

        self._advanced_box = QFrame(self)
        self._advanced_box.setProperty("summaryStrip", True)
        adv_form = QFormLayout(self._advanced_box)
        adv_form.setContentsMargins(12, 10, 12, 10)
        adv_form.setSpacing(8)
        self._tags_edit = QLineEdit(", ".join(record.tags))
        self._tags_edit.setPlaceholderText("4K, 字幕")
        adv_form.addRow("版本标签：", self._tags_edit)
        self._part_edit = QLineEdit(record.part)
        self._part_edit.setPlaceholderText("CD1 / Part1")
        adv_form.addRow("分集标记：", self._part_edit)
        root.addWidget(self._advanced_box)
        self._sync_advanced_section()

        self._err_label = QLabel("")
        self._err_label.setStyleSheet(f"color: {p['danger']}; font-size: 12px; font-weight: 500;")
        self._err_label.setVisible(False)
        root.addWidget(self._err_label)
        root.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("保存")
        btn_save.setProperty("variant", "primary")
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.clicked.connect(self._on_accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_save)
        root.addLayout(btn_row)

    def _toggle_advanced_section(self) -> None:
        self._advanced_expanded = not self._advanced_expanded
        self._sync_advanced_section()

    def _sync_advanced_section(self) -> None:
        self._advanced_box.setVisible(self._advanced_expanded)
        icon_name = "chevron-down" if self._advanced_expanded else "chevron-right"
        self._more_toggle_btn.setIcon(get_icon(icon_name, 14, theme=self._theme))

    def _on_accept(self) -> None:
        if not self._code_edit.text().strip():
            self._err_label.setText("标准编码不能为空")
            self._err_label.setVisible(True)
            self._code_edit.setFocus()
            return
        self.accept()

    def build_updated_record(self) -> DataRecord:
        code = self._code_edit.text().strip().upper()
        tags = _parse_tags_input(self._tags_edit.text())
        part = self._part_edit.text().strip().upper()
        note = self._note_edit.toPlainText().strip()
        if code != self._orig.canonical_code.strip().upper():
            prefix, number = _split_code_prefix_number(code)
            matched_rule = "手动编辑"
        else:
            prefix, number, matched_rule = self._orig.prefix, self._orig.number, self._orig.matched_rule
        return replace(
            self._orig,
            canonical_code=code,
            prefix=prefix,
            number=number,
            tags=tags,
            part=part,
            matched_rule=matched_rule,
            note=note,
        )


class BatchHistoryDialog(QDialog):
    """Import batch history viewer supporting filtering and one-click batch rollback."""

    filter_by_batch_requested = Signal(object)

    def __init__(
        self,
        ctx: AppContext,
        active_batch_id: Optional[int] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._active_batch_id = active_batch_id
        self._theme = "dark" if getattr(ctx.config, "theme", "light") == "dark" else "light"
        self._batches: list[ImportBatch] = []
        self.selected_batch_id: Optional[int] = active_batch_id
        self.action_taken: str = ""

        self.setWindowTitle("批次历史")
        self.resize(700, 420)
        self._setup_ui()
        self.reload_batches()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        self._table = QTableWidget(0, 7, self)
        self._table.setHorizontalHeaderLabels(["批次", "来源", "类型", "新增", "重复", "未识别", "时间"])
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (2, 3, 4, 5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        apply_slim_scrollbars(self._table, theme=self._theme)
        self._table.itemSelectionChanged.connect(self._sync_buttons)
        self._table.doubleClicked.connect(lambda _idx: self._apply_filter())
        root.addWidget(self._table, 1)

        self._empty_label = QLabel("暂无导入批次", self)
        self._empty_label.setProperty("role", "muted")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setVisible(False)
        root.addWidget(self._empty_label)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self._btn_filter = QPushButton("按此批次筛选", self)
        self._btn_filter.setProperty("variant", "primary")
        self._btn_filter.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_filter.clicked.connect(self._apply_filter)
        btn_row.addWidget(self._btn_filter)

        self._btn_clear_filter = QPushButton("清除筛选", self)
        self._btn_clear_filter.setProperty("variant", "ghost")
        self._btn_clear_filter.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_clear_filter.setVisible(self._active_batch_id is not None)
        self._btn_clear_filter.clicked.connect(self._clear_filter)
        btn_row.addWidget(self._btn_clear_filter)

        self._btn_undo = QPushButton("撤销该批次", self)
        self._btn_undo.setProperty("variant", "danger-outline")
        self._btn_undo.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_undo.clicked.connect(lambda: self.undo_selected_batch(confirm=True))
        btn_row.addWidget(self._btn_undo)

        btn_row.addStretch(1)
        self._btn_close = QPushButton("关闭", self)
        self._btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_close.clicked.connect(self.reject)
        btn_row.addWidget(self._btn_close)
        root.addLayout(btn_row)

    def reload_batches(self) -> None:
        self._batches = self.ctx.db.get_batches(limit=200)
        self._table.setRowCount(len(self._batches))
        has_rows = bool(self._batches)
        self._table.setVisible(has_rows)
        self._empty_label.setVisible(not has_rows)

        select_row = 0 if has_rows else -1
        for row_idx, batch in enumerate(self._batches):
            vals = (
                f"#{batch.id}" if batch.id is not None else "-",
                batch.source_name or "-",
                batch.source_type or "-",
                str(batch.added_count),
                str(batch.duplicate_count),
                str(batch.unrecognized_count),
                batch.created_at[:19] if batch.created_at else "-",
            )
            for col_idx, text in enumerate(vals):
                item = QTableWidgetItem(text)
                if col_idx in (0, 2, 3, 4, 5):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self._table.setItem(row_idx, col_idx, item)
            if self._active_batch_id is not None and batch.id == self._active_batch_id:
                select_row = row_idx

        if select_row >= 0:
            self._table.selectRow(select_row)
        self._sync_buttons()

    def current_batch(self) -> Optional[ImportBatch]:
        row = self._table.currentRow()
        if 0 <= row < len(self._batches):
            return self._batches[row]
        return None

    def _sync_buttons(self) -> None:
        batch = self.current_batch()
        valid = batch is not None and batch.id is not None
        self._btn_filter.setEnabled(valid)
        self._btn_undo.setEnabled(valid)

    def _apply_filter(self) -> None:
        batch = self.current_batch()
        if batch is None or batch.id is None:
            return
        self.selected_batch_id = batch.id
        self.action_taken = "filter"
        self.filter_by_batch_requested.emit(batch.id)
        self.accept()

    def _clear_filter(self) -> None:
        self.selected_batch_id = None
        self._active_batch_id = None
        self.action_taken = "clear_filter"
        self.filter_by_batch_requested.emit(None)
        self.accept()

    def undo_selected_batch(self, *, confirm: bool = True) -> int:
        batch = self.current_batch()
        if batch is None or batch.id is None:
            return 0
        bid = batch.id
        if confirm:
            dlg = ScrollableDetailDialog(
                title="确认撤销批次",
                summary=f"确定撤销批次 #{bid}（{batch.source_name or '-'}）？",
                detail_text=f"批次 #{bid} · 新增 {batch.added_count} 条 · {batch.created_at[:19] if batch.created_at else '-'}",
                confirm_mode=True,
                confirm_label="撤销该批次",
                danger=True,
                parent=self,
            )
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return 0
        deleted = self.ctx.undo_batch(bid)
        self.action_taken = "undo"
        if self._active_batch_id == bid:
            self._active_batch_id = None
            self.selected_batch_id = None
            self._btn_clear_filter.setVisible(False)
            self.filter_by_batch_requested.emit(None)
        self.ctx.notify(f"已撤销批次 #{bid}，移除 {deleted} 条记录", "success")
        self.reload_batches()
        return deleted
