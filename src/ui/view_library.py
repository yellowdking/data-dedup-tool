"""View 1: 数据总库 — Paginated async database browser, filters, batch history & record editor."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional
import warnings

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QPushButton, QSizePolicy, QStackedWidget, QTableView, QVBoxLayout, QWidget,
)

from src.core.database import DatabaseError
from src.core.exporter import export_codes_txt, export_records_csv, export_records_excel
from src.core.models import DataRecord
from src.ui.app_context import AppContext
from src.ui.delegates import enhance_table_view
from src.ui.icons import get_icon
from src.ui.library_dialogs import (
    BatchHistoryDialog, DeleteConfirmDialog, RecordEditDialog, collect_trashable_paths,
    find_main_window as _find_main_window, format_delete_result_message, move_paths_to_trash,
    open_local_folder_safely, stop_worker_safely as _stop_worker_safely,
)
from src.ui.table_copy import TableCopyHelper
from src.ui.table_header import TableHeaderManager
from src.ui.table_models import RecordTableModel
from src.ui.theme import get_palette
from src.ui.widgets import EmptyStateWidget, PageHeaderBar, ScrollableDetailDialog, WorkerThread

__all__ = ["LibraryView", "RecordEditDialog", "BatchHistoryDialog", "open_local_folder_safely"]

PAGE_SIZE = 500

_LIB_SORT_COL_MAP: dict[int, str] = {
    0: "canonical_code", 1: "prefix", 2: "tags", 3: "part", 4: "file_name",
    5: "source_name", 6: "file_size", 8: "created_at", 9: "id",
}


def _repolish(widget: QWidget) -> None:
    st = widget.style()
    if st is not None:
        st.unpolish(widget)
        st.polish(widget)


class LibraryView(QWidget):
    """Main database browsing view with async pagination, filters, rapid copy & export."""

    def __init__(self, ctx: AppContext, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._model = RecordTableModel(self, theme=self.ctx.config.theme)
        self._dirty: bool = False
        self._initial_fit_done: bool = False
        self._total_db_records: int = 0
        self._total_matching: int = 0
        self._current_page: int = 1
        self._total_pages: int = 1
        self._active_batch_id: Optional[int] = None
        self._empty_mode: str = ""
        self._delete_btn_active: bool = False

        self._load_gen: int = 0
        self._load_worker: Optional[WorkerThread] = None
        self._retiring_workers: list[WorkerThread] = []
        self._export_worker: Optional[WorkerThread] = None
        self._delete_worker: Optional[WorkerThread] = None

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._on_filter_changed)

        self._setup_ui()
        self.apply_theme(self.ctx.config.theme)
        self.ctx.data_changed.connect(self._on_data_changed)
        self.ctx.db_about_to_switch.connect(self._on_db_about_to_switch)
        self.ctx.db_switched.connect(self._on_db_switched)
        self.ctx.theme_changed.connect(self.apply_theme)
        self.ctx.settings_changed.connect(self._on_settings_changed)
        self.refresh_all()

    @staticmethod
    def _mk_btn(
        text: str, parent: QWidget, *, variant: str = "", compact: bool = False,
        icon_sz: int = 0, fixed_sz: int = 0, visible: bool = True, enabled: bool = True, slot: Any = None,
    ) -> QPushButton:
        b = QPushButton(text, parent)
        if variant:
            b.setProperty("variant", variant)
        if compact:
            b.setProperty("compact", True)
        if icon_sz:
            b.setIconSize(QSize(icon_sz, icon_sz))
        if fixed_sz:
            b.setProperty("iconOnly", True)
            b.setFixedSize(fixed_sz, fixed_sz)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setVisible(visible)
        b.setEnabled(enabled)
        if slot is not None:
            b.clicked.connect(slot)
        return b

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. Slim 48px PageHeaderBar
        self._header = PageHeaderBar("数据总库", parent=self)
        self._dup_pill_btn = self._mk_btn("", self._header, visible=False, slot=self._go_to_duplicates)
        self._dup_pill_btn.setProperty("metricPill", "warning")
        self._header.add_meta_widget(self._dup_pill_btn)

        self._batch_btn = self._mk_btn("批次历史", self._header, variant="ghost", icon_sz=15, slot=self._open_batch_history)
        self._refresh_btn = self._mk_btn("刷新", self._header, variant="ghost", icon_sz=15, slot=self.refresh_all)
        self._export_btn = self._mk_btn("导出", self._header, variant="primary", icon_sz=15)
        export_menu = QMenu(self._export_btn)
        for lbl, fmt in (("导出 Excel", "xlsx"), ("导出 CSV", "csv"), ("导出编码清单", "txt")):
            export_menu.addAction(lbl, lambda f=fmt: self._export(f))
        self._export_btn.setMenu(export_menu)
        for b in (self._batch_btn, self._refresh_btn, self._export_btn):
            self._header.add_action_widget(b)
        root.addWidget(self._header)

        body = QWidget(self)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(20, 12, 20, 12)
        body_layout.setSpacing(10)

        # 2. Virtualized TableView + Craft + TableHeaderManager + TableCopyHelper
        self._table = QTableView(body)
        self._table.setModel(self._model)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._show_context_menu)
        self._table.doubleClicked.connect(self._on_row_double_clicked)

        self._delegate = enhance_table_view(self._table, theme=self.ctx.config.theme, on_code_copied=self._on_inline_code_copied)
        self._header_manager = TableHeaderManager.attach(self._table, "library_main", RecordTableModel.COLUMN_SPECS, self.ctx)
        self._copy_helper = TableCopyHelper(
            self._table, self.ctx, header_manager=self._header_manager, code_column=0, name_column=4,
            code_extractor=self._extract_row_code, name_extractor=self._extract_row_name,
            path_extractor=self._extract_row_path, default_ctrl_c_mode="code", install_shortcuts=True,
        )
        self._table.selectionModel().selectionChanged.connect(self._on_selection_changed)

        for attr, key, fn in (
            ("_sc_delete", Qt.Key.Key_Delete, self._delete_current_selection),
            ("_sc_edit", Qt.Key.Key_Return, self._edit_current_selection),
        ):
            sc = QShortcut(QKeySequence(key), self._table)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)
            setattr(self, attr, sc)
        self._table.installEventFilter(self)

        # 3. Compact 2-row borderless toolbar (prevents clipping at 960x620 & 150% DPI)
        toolbar = QFrame(body)
        toolbar.setProperty("toolbar", True)
        tb_outer = QVBoxLayout(toolbar)
        tb_outer.setContentsMargins(0, 0, 0, 0)
        tb_outer.setSpacing(6)

        tb_row1 = QHBoxLayout()
        tb_row1.setContentsMargins(0, 0, 0, 0)
        tb_row1.setSpacing(6)

        self._search_input = QLineEdit(toolbar)
        self._search_input.setClearButtonEnabled(True)
        self._search_input.setMinimumWidth(160)
        self._search_action = self._search_input.addAction(
            get_icon("search", 15, theme=self.ctx.config.theme), QLineEdit.ActionPosition.LeadingPosition,
        )
        self._search_input.setPlaceholderText("搜索...")
        self._search_input.textChanged.connect(self._on_search_text_changed)
        self._search_input.returnPressed.connect(self._flush_search_now)
        self._search_input.installEventFilter(self)
        tb_row1.addWidget(self._search_input, 1)

        self._copy_btn = self._copy_helper.create_copy_split_button(
            parent=toolbar, primary_variant=False, all_label="复制全部编码", selected_label="复制选中编码",
        )
        self._copy_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        tb_row1.addWidget(self._copy_btn)

        self._delete_btn = self._mk_btn("删除选中", toolbar, icon_sz=15, enabled=False, slot=self._delete_current_selection)
        self._delete_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._col_btn = self._mk_btn("", toolbar, variant="ghost", icon_sz=16, fixed_sz=32, slot=self._open_column_menu)
        tb_row1.addWidget(self._delete_btn)
        tb_row1.addWidget(self._col_btn)
        tb_outer.addLayout(tb_row1)

        tb_row2 = QHBoxLayout()
        tb_row2.setContentsMargins(0, 0, 0, 0)
        tb_row2.setSpacing(6)

        self._filter_combo, self._prefix_combo, self._source_combo = (QComboBox(toolbar) for _ in range(3))
        self._populate_filter_combo()
        self._prefix_combo.addItem("全部前缀", "")
        self._source_combo.addItem("全部来源", "")
        for cmb, max_w in ((self._filter_combo, 160), (self._prefix_combo, 180), (self._source_combo, 200)):
            cmb.setMinimumWidth(108)
            cmb.setMaximumWidth(max_w)
            cmb.currentIndexChanged.connect(lambda _: self._on_filter_changed())
            tb_row2.addWidget(cmb)

        self._batch_chip_btn = self._mk_btn("", toolbar, variant="ghost", compact=True, visible=False, slot=self._clear_batch_filter)
        self._reset_filter_btn = self._mk_btn("重置", toolbar, variant="ghost", compact=True, visible=False, slot=self._reset_filters)
        tb_row2.addWidget(self._batch_chip_btn)
        tb_row2.addWidget(self._reset_filter_btn)
        tb_row2.addStretch(1)
        tb_outer.addLayout(tb_row2)
        body_layout.addWidget(toolbar)

        # 4. Stacked content area (TableView / EmptyStateWidget)
        self._body_stack = QStackedWidget(body)
        self._body_stack.addWidget(self._table)
        self._empty_state = EmptyStateWidget(
            icon_name="database", title="当前数据库为空", subtitle="尚未入库任何记录",
            icon_tone="default", theme=self.ctx.config.theme, parent=body,
        )
        self._body_stack.addWidget(self._empty_state)
        body_layout.addWidget(self._body_stack, 1)

        # 5. Slim footer row: record count + compact pagination
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(6)
        self._footer_label = QLabel("共 0 条")
        self._footer_label.setProperty("role", "subtitle")
        footer.addWidget(self._footer_label)
        footer.addStretch(1)

        self._btn_prev_page = self._mk_btn("上一页", body, variant="ghost", compact=True, enabled=False, slot=self._go_prev_page)
        self._page_label = QLabel("1/1", body)
        self._page_label.setProperty("role", "muted")
        self._page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._btn_next_page = self._mk_btn("下一页", body, variant="ghost", compact=True, enabled=False, slot=self._go_next_page)
        for w in (self._btn_prev_page, self._page_label, self._btn_next_page):
            footer.addWidget(w)

        body_layout.addLayout(footer)
        root.addWidget(body, 1)

    # -- Lifecycle, lazy refresh & theme --

    def cancel_active_workers(self) -> None:
        self._load_gen += 1
        self._search_timer.stop()
        _stop_worker_safely(self._load_worker)
        self._load_worker = None
        for w in list(self._retiring_workers):
            _stop_worker_safely(w)
        self._retiring_workers.clear()
        _stop_worker_safely(self._export_worker)
        self._export_worker = None
        _stop_worker_safely(self._delete_worker)
        self._delete_worker = None

    def eventFilter(self, obj: Any, event: Any) -> bool:
        if event.type() == QEvent.Type.KeyPress:
            if obj is self._search_input and event.key() == Qt.Key.Key_Escape:
                if self._search_input.text():
                    self._search_timer.stop()
                    self._search_input.blockSignals(True)
                    self._search_input.clear()
                    self._search_input.blockSignals(False)
                    self._on_filter_changed()
                return True
            if obj is self._table and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if not event.modifiers():
                    self._edit_current_selection()
                    return True
        return super().eventFilter(obj, event)

    def shutdown(self) -> None:
        self._header_manager.flush()
        self.cancel_active_workers()

    def focus_search(self) -> None:
        self._search_input.setFocus()
        self._search_input.selectAll()

    def mark_dirty(self) -> None:
        self._dirty = True
        if self.isVisible():
            self.refresh_all()

    def on_activated(self) -> None:
        if self._dirty:
            self.refresh_all()
        self._schedule_initial_column_fit()

    def refresh_if_dirty(self) -> None:
        self.on_activated()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._dirty:
            self.refresh_all()
        self._schedule_initial_column_fit()

    def _schedule_initial_column_fit(self) -> None:
        if not self._initial_fit_done:
            QTimer.singleShot(0, self._fit_default_columns_to_viewport)

    def _fit_default_columns_to_viewport(self) -> None:
        if self._initial_fit_done or "library_main" in self.ctx.config.table_layouts:
            self._initial_fit_done = True
            return
        if self._table.viewport().width() <= 200:
            return
        self._initial_fit_done = True
        self._header_manager.reset_to_defaults(save_config=False)

    def _sync_delete_button_style(self, active: bool) -> None:
        self._delete_btn_active = bool(active)
        self._delete_btn.setProperty("variant", "danger-outline" if active else "")
        _repolish(self._delete_btn)
        norm = "dark" if self.ctx.config.theme == "dark" else "light"
        p = get_palette(norm)
        self._delete_btn.setIcon(
            get_icon(
                "trash",
                15,
                p["danger"] if active else p["btn_disabled_text"],
                theme=norm,
                disabled_color=p["btn_disabled_text"],
            )
        )

    def apply_theme(self, theme: str) -> None:
        norm = "dark" if theme == "dark" else "light"
        p = get_palette(norm)
        if hasattr(self._model, "set_theme"):
            self._model.set_theme(norm)
        self._delegate.set_theme(norm)
        self._empty_state.apply_theme(norm)
        self._search_action.setIcon(get_icon("search", 15, p["icon_muted"], theme=norm))
        self._batch_btn.setIcon(get_icon("layers", 15, p["icon_default"], theme=norm))
        self._refresh_btn.setIcon(get_icon("refresh-cw", 15, p["icon_default"], theme=norm))
        self._export_btn.setIcon(
            get_icon("download", 15, p["cta_text"], theme=norm, disabled_color=p["btn_disabled_text"])
        )
        self._col_btn.setIcon(get_icon("columns", 16, p["icon_default"], theme=norm))
        self._sync_delete_button_style(self._delete_btn_active)

    def _on_data_changed(self) -> None:
        if self._active_batch_id is not None:
            try:
                if self.ctx.db.get_batch(self._active_batch_id) is None:
                    self._set_batch_filter(None, refresh=False)
            except Exception:
                pass
        if not self.isVisible():
            self._dirty = True
            return
        self.refresh_all()

    def _on_db_about_to_switch(self) -> None:
        self.cancel_active_workers()

    def _has_active_filters(self) -> bool:
        return bool(
            self._search_input.text().strip()
            or (self._filter_combo.currentData() or "all") != "all"
            or (self._prefix_combo.currentData() or "")
            or (self._source_combo.currentData() or "")
            or self._active_batch_id is not None
        )

    def _sync_reset_btn(self) -> None:
        self._reset_filter_btn.setVisible(self._has_active_filters())

    def _on_search_text_changed(self, _text: str = "") -> None:
        self._sync_reset_btn()
        self._search_timer.start()

    def _flush_search_now(self) -> None:
        if self._search_timer.isActive():
            self._search_timer.stop()
        self._on_filter_changed()

    def _clear_filters_ui(self) -> None:
        self._search_timer.stop()
        self._current_page = 1
        self._set_batch_filter(None, refresh=False)
        for w, fn in (
            (self._search_input, self._search_input.clear),
            (self._filter_combo, lambda: self._filter_combo.setCurrentIndex(0)),
            (self._prefix_combo, lambda: self._prefix_combo.setCurrentIndex(0)),
            (self._source_combo, lambda: self._source_combo.setCurrentIndex(0)),
        ):
            w.blockSignals(True)
            fn()
            w.blockSignals(False)
        self._sync_reset_btn()

    def _on_db_switched(self, _db_path: str) -> None:
        self._clear_filters_ui()
        self._total_db_records = 0
        self._total_matching = 0
        self._total_pages = 1
        self._current_page = 1
        self._model.set_records([], duplicate_codes=set())
        self._copy_helper.update_split_buttons()
        self._dup_pill_btn.setVisible(False)
        self._header.set_metrics(["加载中..."])
        self._update_footer()
        self._footer_label.setText("正在加载...")
        self._body_stack.setCurrentIndex(0)
        self._empty_mode = ""
        if not self.isVisible():
            self._dirty = True
            return
        self.refresh_all()

    def _on_settings_changed(self) -> None:
        prev_mode = self._filter_combo.currentData() or "all"
        self._filter_combo.blockSignals(True)
        self._populate_filter_combo()
        idx = self._filter_combo.findData(prev_mode)
        self._filter_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._filter_combo.blockSignals(False)
        if idx < 0:
            self._on_filter_changed()

    def _populate_filter_combo(self) -> None:
        self._filter_combo.clear()
        self._filter_combo.addItem("全部记录", "all")
        self._filter_combo.addItem("仅重复项", "duplicates")
        self._filter_combo.addItem("仅唯一项", "unique")
        if getattr(self.ctx.config, "show_advanced_fields", False):
            self._filter_combo.addItem("疑似分集", "multipart")

    # -- Batch filter & pagination helpers --

    def _set_batch_filter(self, batch_id: Optional[int], *, refresh: bool = True) -> None:
        self._active_batch_id = int(batch_id) if batch_id is not None else None
        if self._active_batch_id is not None:
            self._batch_chip_btn.setText(f"批次 #{self._active_batch_id} ×")
            self._batch_chip_btn.setVisible(True)
        else:
            self._batch_chip_btn.setVisible(False)
            self._batch_chip_btn.setText("")
        if refresh:
            self._current_page = 1
            self.refresh_table()
        else:
            self._sync_reset_btn()

    def _clear_batch_filter(self) -> None:
        self._set_batch_filter(None, refresh=True)

    def _open_batch_history(self) -> None:
        dlg = BatchHistoryDialog(self.ctx, active_batch_id=self._active_batch_id, parent=self)
        dlg.filter_by_batch_requested.connect(lambda bid: self._set_batch_filter(bid, refresh=True))
        dlg.exec()

    def _on_filter_changed(self) -> None:
        self._sync_reset_btn()
        self._current_page = 1
        self.refresh_table()

    def _go_prev_page(self) -> None:
        if self._current_page > 1:
            self._current_page -= 1
            self.refresh_table()

    def _go_next_page(self) -> None:
        if self._current_page < self._total_pages:
            self._current_page += 1
            self.refresh_table()

    def _current_query_params(self) -> dict[str, Any]:
        sort_col, sort_order = self._header_manager.current_sort()
        sort_by = _LIB_SORT_COL_MAP.get(sort_col, "id")
        sort_desc = (sort_order == Qt.SortOrder.DescendingOrder) if sort_col in _LIB_SORT_COL_MAP else True
        return {
            "search": self._search_input.text().strip(),
            "filter_mode": self._filter_combo.currentData() or "all",
            "prefix": self._prefix_combo.currentData() or "",
            "source_name": self._source_combo.currentData() or "",
            "batch_id": self._active_batch_id,
            "sort_by": sort_by,
            "sort_desc": sort_desc,
        }

    # -- Async data loading, metrics & empty states --

    def refresh_all(self) -> None:
        self._dirty = False
        self._start_load_worker(reload_facets=True)

    def refresh_table(self) -> None:
        self._start_load_worker(reload_facets=False)

    def _start_load_worker(self, *, reload_facets: bool) -> None:
        self._load_gen += 1
        gen, expected_db = self._load_gen, str(self.ctx.db.db_path)
        params, requested_page = self._current_query_params(), max(1, self._current_page)
        filter_kw = {k: params[k] for k in ("search", "filter_mode", "prefix", "source_name", "batch_id")}

        if (prev := self._load_worker) is not None:
            self._load_worker = None
            self._retire_load_worker(prev, timeout_ms=150)

        def _task() -> dict[str, Any]:
            db = self.ctx.db
            total_matching = db.count_records(**filter_kw)
            total_pages = max(1, (total_matching + PAGE_SIZE - 1) // PAGE_SIZE)
            page = min(requested_page, total_pages)
            records = db.query_records(
                **filter_kw, sort_by=params["sort_by"], sort_desc=params["sort_desc"],
                limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE,
            )
            codes = [r.canonical_code for r in records if r.canonical_code]
            code_counts = db.get_code_counts_for_codes(codes) if codes else {}
            return {
                "total_matching": total_matching, "total_pages": total_pages, "page": page,
                "records": records, "dup_codes": {k for k, v in code_counts.items() if v > 1},
                "stats": db.get_stats(),
                "prefixes": db.get_distinct_prefixes() if reload_facets else None,
                "sources": db.get_distinct_sources() if reload_facets else None,
            }

        worker = WorkerThread(_task, parent=self)
        self._load_worker = worker
        worker.succeeded.connect(lambda data, g=gen, dbp=expected_db: self._on_load_succeeded(g, dbp, data))
        worker.failed.connect(lambda err, g=gen, dbp=expected_db: self._on_load_failed(g, dbp, err))
        worker.finished.connect(lambda w=worker: self._on_load_finished(w))
        worker.start()

    def _on_load_succeeded(self, gen: int, expected_db: str, data: dict[str, Any]) -> None:
        if gen != self._load_gen or str(self.ctx.db.db_path) != expected_db:
            return
        if data["prefixes"] is not None:
            self._sync_combo_options(self._prefix_combo, "全部前缀", data["prefixes"])
        if data["sources"] is not None:
            self._sync_combo_options(self._source_combo, "全部来源", data["sources"])

        stats = data["stats"]
        self._total_db_records = stats.total_records
        self._total_matching = data["total_matching"]
        self._total_pages = data["total_pages"]
        self._current_page = data["page"]

        self._model.set_records(data["records"], duplicate_codes=data["dup_codes"])
        self._header_manager.reapply_sort()
        self._copy_helper.update_split_buttons()

        self._header.set_metrics([f"{stats.total_records:,} 条记录", f"{stats.unique_codes:,} 个编码"])
        if stats.duplicate_groups > 0:
            self._dup_pill_btn.setText(f"{stats.duplicate_groups:,} 组重复")
            self._dup_pill_btn.setVisible(True)
        else:
            self._dup_pill_btn.setVisible(False)

        self._update_empty_state()
        self._update_footer()

    def _on_load_failed(self, gen: int, expected_db: str, detail: str) -> None:
        if gen != self._load_gen or str(self.ctx.db.db_path) != expected_db:
            return
        ScrollableDetailDialog("读取数据总库失败", "查询记录时发生错误：", detail, parent=self).exec()

    def _retire_load_worker(self, worker: WorkerThread, *, timeout_ms: int = 150) -> None:
        if worker not in self._retiring_workers:
            self._retiring_workers.append(worker)
        worker.cancel()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            for sig_name in ("progress", "succeeded", "failed", "cancelled"):
                if (sig := getattr(worker, sig_name, None)) is not None:
                    try:
                        sig.disconnect()
                    except (RuntimeError, TypeError):
                        pass
        try:
            if worker.isRunning():
                worker.wait(timeout_ms)
            still_running = worker.isRunning()
        except RuntimeError:
            still_running = False
        if not still_running and worker in self._retiring_workers:
            self._retiring_workers.remove(worker)

    def _on_load_finished(self, worker: WorkerThread) -> None:
        if self._load_worker is worker:
            self._load_worker = None
        if worker in self._retiring_workers:
            self._retiring_workers.remove(worker)

    @staticmethod
    def _sync_combo_options(combo: QComboBox, all_label: str, items: list[str]) -> None:
        current = combo.currentData() or ""
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(all_label, "")
        for val in items:
            combo.addItem(val, val)
        idx = combo.findData(current)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)

    def _update_empty_state(self) -> None:
        if self._total_db_records == 0:
            if self._empty_mode != "empty_db":
                self._empty_mode = "empty_db"
                self._empty_state.set_content(
                    title="当前数据库为空",
                    subtitle="尚未入库任何记录",
                    icon_name="database",
                    icon_tone="default",
                )
                self._empty_state.clear_actions()
                self._empty_state.add_action("前往批量导入", self._go_to_import, variant="primary", icon_name="upload")
                self._empty_state.add_action("打开已有数据库", self._open_existing_db, variant="", icon_name="folder-open")
            self._body_stack.setCurrentIndex(1)
            return

        if self._model.rowCount() == 0:
            if self._empty_mode != "no_match":
                self._empty_mode = "no_match"
                self._empty_state.set_content(
                    title="没有匹配的记录",
                    subtitle="请尝试调整搜索或筛选条件",
                    icon_name="search",
                    icon_tone="default",
                )
                self._empty_state.clear_actions()
                self._empty_state.add_action("重置筛选", self._reset_filters, variant="primary", icon_name="x")
            self._body_stack.setCurrentIndex(1)
            return

        self._empty_mode = ""
        self._body_stack.setCurrentIndex(0)

    def _on_selection_changed(self, *_args) -> None:
        self._update_footer()

    def _update_footer(self) -> None:
        sel_model = self._table.selectionModel()
        selected = len(sel_model.selectedRows()) if sel_model is not None else 0
        can_delete = selected > 0 and not self._is_worker_running(self._delete_worker)
        self._delete_btn.setEnabled(can_delete)
        if can_delete != self._delete_btn_active:
            self._sync_delete_button_style(can_delete)

        base = f"共 {self._total_matching:,} 条"
        self._footer_label.setText(f"{base} · 已选 {selected} 条" if selected > 0 else base)
        self._page_label.setText(f"{self._current_page}/{self._total_pages}")
        self._btn_prev_page.setEnabled(self._current_page > 1)
        self._btn_next_page.setEnabled(self._current_page < self._total_pages)

    def _selected_records(self) -> list[DataRecord]:
        sel_model = self._table.selectionModel()
        if sel_model is None:
            return []
        return [rec for idx in sel_model.selectedRows() if (rec := self._model.record_at(idx.row())) is not None]

    # -- Navigation, column menu & copy extractors --

    def _go_to_duplicates(self) -> None:
        win = _find_main_window(self)
        if win is not None:
            win.switch_view(4)
            return
        idx = self._filter_combo.findData("duplicates")
        if idx >= 0:
            self._filter_combo.setCurrentIndex(idx)

    def _go_to_import(self) -> None:
        win = _find_main_window(self)
        if win is not None:
            win.switch_view(1)

    def _open_existing_db(self) -> None:
        win = _find_main_window(self)
        if win is not None and callable(getattr(win, "open_existing_db", None)):
            win.open_existing_db()
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "打开数据库",
            str(Path(self.ctx.db.db_path).parent),
            "SQLite 数据库 (*.db *.sqlite *.sqlite3);;所有文件 (*.*)",
        )
        if path:
            try:
                self.ctx.switch_database(path)
                fn = getattr(self.ctx, "get_db_display_name", None)
                disp = fn(path) if callable(fn) else Path(path).stem
                self.ctx.notify(f"已打开：{disp}", "success")
            except Exception as exc:
                ScrollableDetailDialog("打开数据库失败", str(exc), parent=self).exec()

    def _reset_filters(self) -> None:
        self._clear_filters_ui()
        self.refresh_table()

    def _open_column_menu(self) -> None:
        self._header_manager.open_column_menu(self._col_btn.mapToGlobal(QPoint(0, self._col_btn.height() + 4)))

    def _extract_row_code(self, row: int) -> str:
        rec = self._model.record_at(row)
        return rec.canonical_code if rec is not None else ""

    def _extract_row_name(self, row: int) -> str:
        rec = self._model.record_at(row)
        return (rec.file_name or rec.raw_text) if rec is not None else ""

    def _extract_row_path(self, row: int) -> str:
        rec = self._model.record_at(row)
        return rec.full_path if rec is not None else ""

    def _on_inline_code_copied(self, code: str) -> None:
        self.ctx.notify(f"已复制：{code}", "success")

    # -- Record edit & context menu --

    def _on_row_double_clicked(self, index) -> None:
        if index.isValid() and (rec := self._model.record_at(index.row())) is not None:
            self._open_edit_dialog(rec)

    def _edit_current_selection(self) -> None:
        records = self._selected_records()
        if not records:
            return
        idx = self._table.currentIndex()
        sel_model = self._table.selectionModel()
        if idx.isValid() and sel_model is not None and sel_model.isRowSelected(idx.row(), idx.parent()):
            if (rec := self._model.record_at(idx.row())) is not None:
                self._open_edit_dialog(rec)
                return
        self._open_edit_dialog(records[0])

    def _open_edit_dialog(self, record: DataRecord) -> None:
        dlg = RecordEditDialog(
            record,
            parent=self,
            show_advanced_fields=bool(getattr(self.ctx.config, "show_advanced_fields", False)),
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        updated = dlg.build_updated_record()
        try:
            if self.ctx.db.update_record(updated):
                self.ctx.notify(f"已更新 #{updated.id}（{updated.canonical_code}）", "success")
                self.ctx.data_changed.emit()
            else:
                self.ctx.notify("未找到该记录", "warning")
        except (DatabaseError, ValueError, OSError, Exception) as exc:
            ScrollableDetailDialog("更新记录失败", "保存修改时发生错误：", str(exc), parent=self).exec()

    def _delete_current_selection(self) -> None:
        records = self._selected_records()
        if records:
            self._delete_selected(records)

    def _show_context_menu(self, pos: QPoint) -> None:
        index = self._table.indexAt(pos)
        if index.isValid() and index.row() not in self._copy_helper.selected_rows():
            self._table.selectRow(index.row())

        records = self._selected_records()
        if not records:
            return
        selected_rows = self._copy_helper.selected_rows()

        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        if len(records) == 1:
            menu.addAction("编辑详情", lambda: self._open_edit_dialog(records[0]))
            menu.addSeparator()

        self._copy_helper.populate_context_menu(menu, rows=selected_rows)

        if len(records) == 1 and records[0].full_path:
            menu.addSeparator()
            menu.addAction(
                "打开所在目录",
                lambda _=False, fp=records[0].full_path: open_local_folder_safely(fp, self.ctx),
            )

        menu.addSeparator()
        menu.addAction(f"删除选中 ({len(records)} 条)", lambda: self._delete_selected(records))
        menu.exec(self._table.viewport().mapToGlobal(pos))

    # -- Threaded delete & export --

    def _is_worker_running(self, worker: Optional[WorkerThread]) -> bool:
        if worker is None:
            return False
        try:
            return worker.isRunning()
        except RuntimeError:
            return False

    def _delete_selected(self, records: list[DataRecord]) -> None:
        if self._is_worker_running(self._delete_worker):
            self.ctx.notify("正在执行删除，请稍候...", "warning")
            return
        ids = [r.id for r in records if r.id is not None]
        if not ids:
            return

        trash_paths = collect_trashable_paths(records)
        preview = [f"[{r.canonical_code}] {r.file_name or r.raw_text}" for r in records[:100]]
        if len(records) > 100:
            preview.append(f"... 共 {len(records)} 条")

        dlg = DeleteConfirmDialog(
            title="确认删除", summary=f"确定删除选中的 {len(ids)} 条记录？",
            detail_text="\n".join(preview), confirm_label=f"删除 ({len(ids)})",
            trash_paths=trash_paths, parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        move_to_trash = dlg.should_move_to_trash()
        self._table.setEnabled(False)
        self._delete_btn.setEnabled(False)
        self._sync_delete_button_style(False)
        self._footer_label.setText(f"正在删除 {len(ids)} 条...")

        def _task() -> tuple[int, int, list[str]]:
            deleted = self.ctx.db.delete_records(ids)
            trashed, failed = move_paths_to_trash(trash_paths) if (move_to_trash and trash_paths) else (0, [])
            return deleted, trashed, failed

        worker = WorkerThread(_task, parent=self)
        self._delete_worker = worker
        worker.succeeded.connect(lambda res, m=move_to_trash: self._on_delete_succeeded(res, m))
        worker.failed.connect(self._on_delete_failed)
        worker.finished.connect(lambda w=worker: self._on_delete_finished(w))
        worker.start()

    def _on_delete_succeeded(self, res: tuple[int, int, list[str]], move_to_trash: bool) -> None:
        self._table.setEnabled(True)
        deleted, trashed, failed = res
        msg, level = format_delete_result_message(deleted, move_to_trash, trashed, failed)
        self.ctx.notify(msg, level)
        self.ctx.data_changed.emit()

    def _on_delete_failed(self, detail: str) -> None:
        self._table.setEnabled(True)
        self._update_footer()
        ScrollableDetailDialog("删除记录失败", "删除过程中发生错误：", detail, parent=self).exec()

    def _on_delete_finished(self, worker: WorkerThread) -> None:
        if self._delete_worker is worker:
            self._delete_worker = None
        self._table.setEnabled(True)
        self._update_footer()

    def _export(self, fmt: str) -> None:
        if self._is_worker_running(self._export_worker):
            self.ctx.notify("正在导出，请稍候...", "warning")
            return
        if self._total_matching == 0:
            self.ctx.notify("当前没有可导出的记录", "warning")
            return

        default_dir = self.ctx.config.default_export_dir or str(Path.home() / "Desktop")
        ext_map = {
            "xlsx": ("Excel 工作簿 (*.xlsx)", "数据总库导出.xlsx"),
            "csv": ("CSV 表格 (*.csv)", "数据总库导出.csv"),
            "txt": ("编码清单 (*.txt)", "标准编码清单.txt"),
        }
        file_filter, default_name = ext_map[fmt]
        save_path, _ = QFileDialog.getSaveFileName(
            self, "导出保存位置", str(Path(default_dir) / default_name), file_filter
        )
        if not save_path:
            return

        try:
            self.ctx.config.default_export_dir = str(Path(save_path).parent)
            self.ctx.config_manager.save()
        except OSError:
            pass

        params = self._current_query_params()
        self._export_btn.setEnabled(False)
        self._footer_label.setText(f"正在导出至 {Path(save_path).name}...")

        def _task() -> str:
            db = self.ctx.db
            records = db.query_records(**params, limit=None)
            if fmt == "xlsx":
                export_records_excel(records, save_path, code_counts=db.get_code_counts(), stats=db.get_stats())
            elif fmt == "csv":
                export_records_csv(records, save_path, code_counts=db.get_code_counts())
            else:
                export_codes_txt(records, save_path, unique=True, sort_codes=True)
            return save_path

        worker = WorkerThread(_task, parent=self)
        self._export_worker = worker
        worker.succeeded.connect(self._on_export_succeeded)
        worker.failed.connect(self._on_export_failed)
        worker.finished.connect(lambda w=worker: self._on_export_finished(w))
        worker.start()

    def _on_export_succeeded(self, save_path: str) -> None:
        self._export_btn.setEnabled(True)
        self._update_footer()
        self.ctx.notify(f"导出成功：{Path(save_path).name}", "success")

    def _on_export_failed(self, detail: str) -> None:
        self._export_btn.setEnabled(True)
        self._update_footer()
        ScrollableDetailDialog("导出失败", "导出过程中发生错误：", detail, parent=self).exec()

    def _on_export_finished(self, worker: WorkerThread) -> None:
        if self._export_worker is worker:
            self._export_worker = None
        self._export_btn.setEnabled(True)
