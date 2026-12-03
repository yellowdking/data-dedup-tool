"""Headless PySide6 regression tests for v2.1.0 features and P0/P2 fixes."""

from __future__ import annotations

import os
import time
import tomllib
import warnings
from pathlib import Path
from typing import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication

from src.core.config import ConfigManager
from src.core.io_utils import is_safe_local_file_for_trash
from src.core.models import DataRecord, ImportBatch
from src.ui.app_context import AppContext
from src.ui.library_dialogs import (
    BatchHistoryDialog,
    DeleteConfirmDialog,
    RecordEditDialog,
    collect_trashable_paths,
    move_paths_to_trash,
)
from src.ui.main_window import _FALLBACK_VERSION, APP_VERSION, MainWindow
from src.ui.theme import (
    get_active_density,
    get_active_preset,
    get_table_row_height,
    set_active_appearance,
)
from src.ui.view_duplicates import DuplicatesView
from src.ui.view_settings import SettingsView
from src.ui.widgets import WorkspaceSwitcher


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-v21-features", "-platform", "offscreen"])
    assert isinstance(app, QApplication)
    return app


def _wait_until(
    predicate: Callable[[], bool],
    timeout_s: float = 10.0,
    poll_interval: float = 0.015,
) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            QApplication.processEvents()
            return True
        time.sleep(poll_interval)
    QApplication.processEvents()
    return bool(predicate())


@pytest.fixture
def isolated_ctx(qapp: QApplication, tmp_path: Path):
    cfg_mgr = ConfigManager(data_dir=tmp_path / "app_data")
    ctx = AppContext(config_manager=cfg_mgr)
    try:
        yield ctx
    finally:
        ctx.close()
        QApplication.processEvents()


def test_record_edit_dialog_validation_and_save(qapp: QApplication) -> None:
    rec = DataRecord(
        id=42,
        canonical_code="ABC-001",
        prefix="ABC",
        number="001",
        raw_text="ABC-001.mp4",
        file_name="ABC-001.mp4",
        source_type="txt",
        source_name="seed.txt",
        note="old note",
    )
    dlg = RecordEditDialog(rec)
    try:
        dlg._code_edit.setText("   ")
        dlg._on_accept()
        assert dlg._err_label.isHidden() is False
        assert dlg._err_label.text() == "标准编码不能为空"
        assert dlg.result() != RecordEditDialog.DialogCode.Accepted

        dlg._code_edit.setText("xyz-099")
        dlg._note_edit.setPlainText("updated note")
        dlg._tags_edit.setText("4K, 字幕")
        dlg._part_edit.setText("cd2")
        dlg._on_accept()
        assert dlg.result() == RecordEditDialog.DialogCode.Accepted

        updated = dlg.build_updated_record()
        assert updated.canonical_code == "XYZ-099"
        assert updated.prefix == "XYZ"
        assert updated.number == "099"
        assert updated.matched_rule == "手动编辑"
        assert updated.note == "updated note"
        assert updated.tags == ["4K", "字幕"]
        assert updated.part == "CD2"
    finally:
        dlg.close()
        dlg.deleteLater()
        QApplication.processEvents()


def test_batch_history_dialog_filter_and_undo(isolated_ctx: AppContext) -> None:
    b1 = isolated_ctx.db.create_batch(
        ImportBatch(source_type="txt", source_name="batch_one.txt", total_count=1, added_count=1)
    ).id
    b2 = isolated_ctx.db.create_batch(
        ImportBatch(source_type="txt", source_name="batch_two.txt", total_count=2, added_count=2)
    ).id
    assert b1 is not None and b2 is not None
    isolated_ctx.db.add_records(
        [
            DataRecord(
                canonical_code="B1-001",
                prefix="B1",
                number="001",
                raw_text="B1-001.mp4",
                file_name="B1-001.mp4",
                source_type="txt",
                source_name="batch_one.txt",
                batch_id=b1,
            ),
            DataRecord(
                canonical_code="B2-001",
                prefix="B2",
                number="001",
                raw_text="B2-001.mp4",
                file_name="B2-001.mp4",
                source_type="txt",
                source_name="batch_two.txt",
                batch_id=b2,
            ),
            DataRecord(
                canonical_code="B2-002",
                prefix="B2",
                number="002",
                raw_text="B2-002.mp4",
                file_name="B2-002.mp4",
                source_type="txt",
                source_name="batch_two.txt",
                batch_id=b2,
            ),
        ]
    )

    dlg = BatchHistoryDialog(isolated_ctx)
    try:
        assert dlg._table.rowCount() == 2
        assert dlg._btn_undo.text() == "撤销该批次"

        seen_filters: list[object] = []
        dlg.filter_by_batch_requested.connect(seen_filters.append)

        # Select batch_two row and filter by it
        target_row = next(i for i, b in enumerate(dlg._batches) if b.id == b2)
        dlg._table.selectRow(target_row)
        dlg._apply_filter()
        assert dlg.selected_batch_id == b2
        assert dlg.action_taken == "filter"
        assert seen_filters == [b2]

        # Undo selected batch_two without modal prompt
        dlg._table.selectRow(target_row)
        deleted = dlg.undo_selected_batch(confirm=False)
        assert deleted == 2
        assert isolated_ctx.db.count_records(batch_id=b2) == 0
        assert isolated_ctx.db.count_records(batch_id=b1) == 1
    finally:
        dlg.close()
        dlg.deleteLater()
        QApplication.processEvents()


def test_duplicates_filtered_safe_deletion_and_recycle_bin(
    isolated_ctx: AppContext,
    tmp_path: Path,
) -> None:
    isolated_ctx.db.add_records(
        [
            DataRecord(
                canonical_code="AAA-001",
                prefix="AAA",
                number="001",
                raw_text="AAA-001_a.mp4",
                file_name="AAA-001_a.mp4",
                source_type="txt",
                source_name="a.txt",
            ),
            DataRecord(
                canonical_code="AAA-001",
                prefix="AAA",
                number="001",
                raw_text="AAA-001_b.mp4",
                file_name="AAA-001_b.mp4",
                source_type="txt",
                source_name="a.txt",
            ),
            DataRecord(
                canonical_code="BBB-002",
                prefix="BBB",
                number="002",
                raw_text="BBB-002_a.mp4",
                file_name="BBB-002_a.mp4",
                source_type="txt",
                source_name="b.txt",
            ),
            DataRecord(
                canonical_code="BBB-002",
                prefix="BBB",
                number="002",
                raw_text="BBB-002_b.mp4",
                file_name="BBB-002_b.mp4",
                source_type="txt",
                source_name="b.txt",
            ),
        ]
    )

    view = DuplicatesView(isolated_ctx)
    try:
        assert _wait_until(lambda: view._model.rowCount() == 4, timeout_s=10.0)
        aaa_first = next(r for r in view._model._record_map.values() if r.canonical_code == "AAA-001")
        assert aaa_first.id is not None

        # Check hidden AAA-001 record, then filter to BBB-002
        view._model.set_checked_ids([aaa_first.id])
        view._search_input.setText("BBB-002")
        view._apply_search_filter()
        QApplication.processEvents()

        assert view._model.rowCount() == 2
        assert view._model.get_checked_record_ids(visible_only=True) == []
        assert view._model.checked_count(visible_only=True) == 0
        assert view._model.checked_count(visible_only=False) == 1

        # Deleting while filtered to BBB-002 MUST NOT touch hidden AAA-001
        view._delete_checked()
        assert isolated_ctx.db.count_records() == 4

        # check_all while filtered checks only visible BBB-002 rows
        checked_visible = view.check_all()
        assert checked_visible == 2
        visible_ids = view._model.get_checked_record_ids(visible_only=True)
        assert len(visible_ids) == 2
        assert aaa_first.id not in visible_ids
    finally:
        view.shutdown()
        view.deleteLater()
        QApplication.processEvents()

    # Recycle Bin safety: temp local file accepted & moved to trash; UNC paths rejected
    local_file = tmp_path / "trash_target.mp4"
    local_file.write_bytes(b"dummy")
    unc_path = r"\\fileserver\share\movie.mp4"
    assert is_safe_local_file_for_trash(str(local_file)) is True
    assert is_safe_local_file_for_trash(unc_path) is False
    assert is_safe_local_file_for_trash("//fileserver/share/movie.mp4") is False
    assert is_safe_local_file_for_trash("file://fileserver/share/movie.mp4") is False

    records_for_trash = [
        DataRecord(canonical_code="LOC-001", source_type="folder", full_path=str(local_file)),
        DataRecord(canonical_code="UNC-001", source_type="folder", full_path=unc_path),
    ]
    trash_paths = collect_trashable_paths(records_for_trash)
    assert trash_paths == [str(local_file)]

    dlg = DeleteConfirmDialog(
        title="确认删除",
        summary="确认删除",
        trash_paths=trash_paths,
    )
    try:
        assert dlg.trash_checkbox is not None
        assert dlg.trash_checkbox.isChecked() is False
        assert dlg.should_move_to_trash() is False
        dlg.trash_checkbox.setChecked(True)
        assert dlg.should_move_to_trash() is True
    finally:
        dlg.close()
        dlg.deleteLater()
        QApplication.processEvents()

    moved, failed = move_paths_to_trash([str(local_file), unc_path])
    assert moved == 1
    assert failed == [unc_path]
    assert not local_file.exists()


def test_main_window_clipboard_appearance_and_close_after_shutdown(
    isolated_ctx: AppContext,
) -> None:
    pyproject_ver = tomllib.loads(
        (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    )["project"]["version"]
    assert _FALLBACK_VERSION == pyproject_ver
    assert APP_VERSION.startswith(f"v{_FALLBACK_VERSION}")
    isolated_ctx.db.add_records(
        [
            DataRecord(
                canonical_code="CLIP-001",
                prefix="CLIP",
                number="001",
                raw_text="CLIP-001.mp4",
                file_name="CLIP-001.mp4",
                source_type="txt",
                source_name="seed.txt",
            )
        ]
    )

    win = MainWindow(isolated_ctx)
    try:
        assert any(sc.key().toString() == "Ctrl+Shift+V" for sc in win._shortcuts)

        # Empty clipboard notifies cleanly without switching view
        QApplication.clipboard().setText("   ")
        notices: list[tuple[str, str]] = []
        isolated_ctx.toast_requested.connect(lambda m, lvl: notices.append((m, lvl)))
        win._quick_compare_clipboard()
        assert any("剪贴板为空" in msg for msg, _ in notices)
        assert win._stack.currentIndex() == 0

        # Non-empty clipboard switches to CompareView Mode A and compares
        QApplication.clipboard().setText("CLIP-001\nCLIP-999")
        win._quick_compare_clipboard()
        assert win._stack.currentIndex() == 3
        assert win.compare_view._mode_tabs.currentIndex() == 0
        assert _wait_until(
            lambda: win.compare_view._db_compare_result is not None
            and not win.compare_view._is_worker_running(win.compare_view._db_worker),
            timeout_s=10.0,
        )
        res = win.compare_view._db_compare_result
        assert res is not None
        assert len(res.matched_in_db) == 1
        assert len(res.not_in_db) == 1

        # Live fluent preset + compact density (30px) switching via SettingsView
        sv = win.settings_view
        assert isinstance(sv, SettingsView)
        assert sv._rules_table.isSortingEnabled() is False
        assert sv._rules_table.horizontalHeader().isSortIndicatorShown() is False
        assert sv._chk_show_advanced.text() == "显示进阶字段"
        assert sv._chk_auto_backup.text() == "操作前自动备份"
        assert sv._chk_default_ignore.text() == "忽略伴随扩展名"

        idx_fluent = sv._combo_ui_preset.findData("fluent")
        idx_compact = sv._combo_table_density.findData("compact")
        assert idx_fluent >= 0 and idx_compact >= 0
        sv._combo_ui_preset.setCurrentIndex(idx_fluent)
        sv._combo_table_density.setCurrentIndex(idx_compact)
        QApplication.processEvents()

        assert isolated_ctx.config.ui_preset == "fluent"
        assert isolated_ctx.config.table_density == "compact"
        assert get_active_preset() == "fluent"
        assert get_active_density() == "compact"
        assert get_table_row_height() == 30
        assert win.library_view._table.verticalHeader().defaultSectionSize() == 30
        assert win.duplicates_view._table.verticalHeader().defaultSectionSize() == 30

        # Shutdown before closeEvent MUST NOT prevent closeEvent from saving geometry
        win.resize(1120, 740)
        QApplication.processEvents()
        win.shutdown()
        assert win._is_shut_down is True
        assert win._geometry_saved is False

        win.close()
        QApplication.processEvents()
        assert win._geometry_saved is True

        reloaded = ConfigManager(data_dir=isolated_ctx.config_manager.data_dir)
        assert reloaded.config.window_geometry.width == win.width()
        assert reloaded.config.window_geometry.height == win.height()
        assert reloaded.config.ui_preset == "fluent"
        assert reloaded.config.table_density == "compact"
    finally:
        set_active_appearance("linear", "comfortable")
        win.deleteLater()
        QApplication.processEvents()


def test_main_window_zero_flash_lazy_views_scoped_theme_and_dnd(
    isolated_ctx: AppContext,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    isolated_ctx.config_manager.update_window_geometry(
        width=1200, height=760, x=None, y=None, maximized=True, qt_geometry_b64=""
    )
    app = QApplication.instance()
    assert app is not None
    app.setStyleSheet("QWidget { color: #000000; }")

    win = MainWindow(isolated_ctx)
    try:
        # Zero-flash: maximized state applied without showing during __init__
        assert win.isVisible() is False
        assert bool(win.windowState() & Qt.WindowState.WindowMaximized) is True
        assert app.styleSheet() == ""

        # Lazy view instantiation: only LibraryView (slot 0) built at startup
        assert win._views[0] is not None
        assert all(v is None for v in win._views[1:])

        # Scoped theme switch updates active view & marks other instantiated views dirty
        sv = win.settings_view
        assert win._views[5] is sv
        assert f"当前库：默认总库 · {isolated_ctx.db.db_path}" == sv._db_path_label.text()

        isolated_ctx.set_theme("dark")
        QApplication.processEvents()
        assert app.styleSheet() == ""
        assert 5 in win._theme_dirty_views
        # Accessing @property flushes dirty theme onto inactive view cleanly
        assert win.settings_view is sv
        assert 5 not in win._theme_dirty_views

        # db_renamed updates WorkspaceSwitcher & SettingsView label in-place
        isolated_ctx.rename_database("我的归档*")
        QApplication.processEvents()
        assert win.workspace_switcher.display_name == "我的归档*"
        assert "当前库：我的归档* · " in sv._db_path_label.text()

        # Window-level drag-and-drop for document files switches to ImportView and queues them
        sample_txt = tmp_path / "dropped_codes.txt"
        sample_txt.write_text("ABC-123.mp4\n", encoding="utf-8")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample_txt))])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            drag_ev = QDragEnterEvent(
                QPointF(10, 10).toPoint(),
                Qt.DropAction.CopyAction,
                mime,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            drop_ev = QDropEvent(
                QPointF(10, 10).toPoint(),
                Qt.DropAction.CopyAction,
                mime,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        win.dragEnterEvent(drag_ev)
        assert drag_ev.isAccepted() is True

        win.dropEvent(drop_ev)
        assert drop_ev.isAccepted() is True
        assert win._stack.currentIndex() == 1
        assert str(sample_txt) in win.import_view._queued_paths
        assert _wait_until(lambda: win.import_view._current_preview is not None, timeout_s=10.0)

        # SettingsView _test_input binds Ctrl+Return to run_parser_test immediately
        sv._test_input.setPlainText("XYZ-789.mp4")
        sv._test_timer.stop()
        ctrl_ret_sc = next(
            sc for sc in sv._test_input.findChildren(type(win._shortcuts[0]))
            if sc.key().toString() in ("Ctrl+Return", "Ctrl+Enter")
        )
        ctrl_ret_sc.activated.emit()
        assert sv._test_table.rowCount() == 1
        assert sv._test_table.item(0, 2).text() == "XYZ-789"

        # Dropping a .db file asks confirmation and switches database
        from src.core.database import DatabaseRepository
        from src.ui.widgets import ScrollableDetailDialog

        dropped_db = tmp_path / "dropped_archive.db"
        repo = DatabaseRepository(dropped_db)
        repo.close()
        monkeypatch.setattr(
            ScrollableDetailDialog,
            "exec",
            lambda _self: ScrollableDetailDialog.DialogCode.Accepted,
        )
        db_mime = QMimeData()
        db_mime.setUrls([QUrl.fromLocalFile(str(dropped_db))])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            db_drop = QDropEvent(
                QPointF(10, 10).toPoint(),
                Qt.DropAction.CopyAction,
                db_mime,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        win.dropEvent(db_drop)
        assert db_drop.isAccepted() is True
        assert Path(isolated_ctx.db.db_path).resolve() == dropped_db.resolve()
        assert win.workspace_switcher.display_name == "dropped_archive"
    finally:
        win.shutdown()
        win.deleteLater()
        QApplication.processEvents()
