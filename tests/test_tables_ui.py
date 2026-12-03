"""Headless Qt UI, dialog, geometry, and cancellation tests for Multi-Table Studio."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import docx
import openpyxl
import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QDialog

from src.core.config import ConfigManager
from src.core.table_data import DataTable, TableDedupConfig, TableMergeConfig
from src.core.table_dedup import run_multi_table_dedup
from src.core.table_merge import merge_tables
from src.ui.app_context import AppContext
from src.ui.main_window import MainWindow
from src.ui.tables_dialogs import (
    _ColumnManagerDialog,
    _ImportOptionsDialog,
    _PerTableKeyDialog,
    _RowDetailDialog,
    _call_load_tables_from_file,
    _escape_mnemonic,
    _inspect_file_for_import,
)
from src.ui.theme import build_stylesheet
from src.ui.view_tables import TablesView


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-tables-ui", "-platform", "offscreen"])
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
    data_dir = tmp_path / "app_data"
    cfg_mgr = ConfigManager(data_dir=data_dir)
    ctx = AppContext(config_manager=cfg_mgr)
    try:
        yield ctx
    finally:
        ctx.close()
        QApplication.processEvents()


def _assert_no_overlap_or_clip(container, named_widgets: list[tuple[str, object]], label: str) -> None:
    rects: list[tuple[str, QRect]] = []
    for name, w in named_widgets:
        if not w.isVisibleTo(container):
            continue
        pos = w.mapTo(container, QPoint(0, 0))
        rect = QRect(pos.x(), pos.y(), w.width(), w.height())
        rects.append((name, rect))
        assert rect.width() > 6 and rect.height() > 6, f"[{label}] {name} crushed: {rect}"
        assert rect.left() >= -2 and rect.right() <= container.width() + 2, (
            f"[{label}] {name} clipped: {rect} vs container_w={container.width()}"
        )
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            n1, r1 = rects[i]
            n2, r2 = rects[j]
            if r1.intersects(r2):
                inter = r1.intersected(r2)
                assert inter.width() <= 1 or inter.height() <= 1, (
                    f"[{label}] overlap between {n1} {r1} and {n2} {r2}"
                )


# ======================================================================
# 1. Dialogs & File Inspection (tables_dialogs.py)
# ======================================================================


def test_escape_mnemonic_and_row_detail_dialog(qapp: QApplication) -> None:
    assert _escape_mnemonic("A&B") == "A&&B"
    assert _escape_mnemonic("") == ""

    dlg = _RowDetailDialog(
        title="详情",
        headers=["编码", "备注"],
        values=["ABC-001", "示例内容"],
        subtitle="",
        can_jump=True,
    )
    try:
        dlg._copy_all()
        clip = QApplication.clipboard().text()
        assert "编码: ABC-001" in clip
        assert "备注: 示例内容" in clip
        assert dlg.jump_requested is False
        dlg._on_jump()
        assert dlg.jump_requested is True
        assert dlg.result() == QDialog.DialogCode.Accepted
    finally:
        dlg.deleteLater()


def test_per_table_key_dialog_slots_warnings_and_clear(qapp: QApplication) -> None:
    t1 = DataTable("t1", "表一", ["编码", "名称", "备注"], [["A1", "甲", "x"]])
    t2 = DataTable("t2", "表二", ["编号", "名称", "备注"], [["A1", "甲", "y"]])

    dlg = _PerTableKeyDialog([t1, t2], {"t1": ["编码"]}, default_column="名称")
    try:
        assert dlg._slot_count == 1
        assert dlg.get_key_mapping() == {"t1": ["编码"], "t2": ["名称"]}

        dlg._add_slot()
        assert dlg._slot_count == 2
        dlg._combos_by_table["t1"][1].setCurrentIndex(2)  # "名称"
        dlg._update_warnings()
        # t1 has 2 slots, t2 has 1 -> mismatch warning shown
        assert dlg._warn_lbl.isVisibleTo(dlg) or bool(dlg._warn_lbl.text())

        # Duplicate column in t1 triggers duplicate warning & dedup in mapping
        dlg._combos_by_table["t1"][1].setCurrentIndex(1)  # "编码" again
        dlg._update_warnings()
        assert "重复" in dlg._warn_lbl.text()
        assert dlg.get_key_mapping()["t1"] == ["编码"]

        dlg._remove_slot()
        assert dlg._slot_count == 1

        dlg._on_clear_and_accept()
        assert dlg.was_cleared is True
        assert dlg.get_key_mapping() == {}
    finally:
        dlg.deleteLater()


def test_column_manager_dialog_rename_prune_validation(qapp: QApplication) -> None:
    tbl = DataTable(
        "t1",
        "测试表",
        ["colA", "colB", "colC"],
        [["1", "x", ""], ["2", "y", "z"]],
    )
    dlg = _ColumnManagerDialog(tbl)
    try:
        assert len(dlg._keep_checks) == 3
        dlg._name_edits[0].setText("统一列")
        dlg._name_edits[1].setText("统一列")  # intentional duplicate -> disambiguated
        dlg._keep_checks[2].setChecked(False)

        plan = dlg.get_column_plan()
        assert plan == [(0, "统一列"), (1, "统一列_2")]

        dlg._reset_names()
        assert [e.text() for e in dlg._name_edits] == ["colA", "colB", "colC"]

        # Unchecking all columns shows validation error and rejects accept
        for chk in dlg._keep_checks:
            chk.setChecked(False)
        dlg._validate_and_accept()
        assert dlg._err_lbl.isVisible() or bool(dlg._err_lbl.text())
        assert dlg.result() != QDialog.DialogCode.Accepted

        dlg._keep_checks[0].setChecked(True)
        dlg._validate_and_accept()
        assert dlg.result() == QDialog.DialogCode.Accepted
    finally:
        dlg.deleteLater()


def test_import_options_dialog_and_file_inspection(qapp: QApplication, tmp_path: Path) -> None:
    xlsx_path = tmp_path / "multi_sheet.xlsx"
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "R&D"
    ws1.append(["说明行"])
    ws1.append(["编码", "名称"])
    ws1.append(["ABC-001", "项目一"])
    ws2 = wb.create_sheet("Sheet2")
    ws2.append(["编码", "名称"])
    ws2.append(["DEF-002", "项目二"])
    wb.save(xlsx_path)
    wb.close()

    docx_path = tmp_path / "doc_sample.docx"
    doc = docx.Document()
    doc.add_paragraph("正文 ABC-100 说明")
    wt = doc.add_table(rows=2, cols=2)
    wt.cell(0, 0).text = "编码"
    wt.cell(0, 1).text = "状态"
    wt.cell(1, 0).text = "XYZ-009"
    wt.cell(1, 1).text = "正常"
    doc.save(docx_path)

    csv_path = tmp_path / "plain.csv"
    csv_path.write_text("编码,数量\nABC-001,10\n", encoding="utf-8-sig")

    spec_x = _inspect_file_for_import(str(xlsx_path))
    spec_w = _inspect_file_for_import(str(docx_path))
    spec_c = _inspect_file_for_import(str(csv_path))
    assert spec_x["kind"] == "excel" and spec_x["sheets"] == ["R&D", "Sheet2"]
    assert spec_w["kind"] == "word" and len(spec_w["tables"]) == 1 and spec_w["paragraph_count"] >= 1
    assert spec_c["kind"] == "csv"

    dlg = _ImportOptionsDialog([spec_x, spec_w, spec_c])
    try:
        # Select row 2 header for Excel and toggle paragraph import for Word
        dlg._controls_by_path[str(xlsx_path)]["header_combo"].setCurrentIndex(1)
        dlg._controls_by_path[str(xlsx_path)]["sheet_checks"][1].setChecked(False)
        dlg._controls_by_path[str(docx_path)]["chk_paragraphs"].setChecked(True)
        dlg._controls_by_path[str(docx_path)]["chk_nested"].setChecked(True)

        opts = dlg.get_options()
        assert opts[str(xlsx_path)]["has_header"] is True
        assert opts[str(xlsx_path)]["header_row"] == 1
        assert opts[str(xlsx_path)]["sheet_names"] == ["R&D"]
        assert opts[str(docx_path)]["table_indices"] == [1]
        assert opts[str(docx_path)]["include_paragraphs_as_table"] is True
        assert opts[str(docx_path)]["include_nested_tables"] is True

        loaded = _call_load_tables_from_file(str(xlsx_path), opts[str(xlsx_path)], None)
        assert len(loaded) == 1
        assert loaded[0].headers == ["编码", "名称"]

        with pytest.raises(InterruptedError):
            _inspect_file_for_import(str(xlsx_path), cancel_check=lambda: True)
        with pytest.raises(InterruptedError):
            _call_load_tables_from_file(str(xlsx_path), opts[str(xlsx_path)], None, cancel_check=lambda: True)
    finally:
        dlg.deleteLater()


# ======================================================================
# 2. 960x620 Geometry & Zero-Overlap / Zero-Crushing Assertions
# ======================================================================


def test_tables_view_960x620_geometry_zero_overlap_and_crushing(
    qapp: QApplication,
    isolated_ctx: AppContext,
) -> None:
    qapp.setStyleSheet(build_stylesheet("light"))
    win = MainWindow(isolated_ctx)
    win.resize(960, 620)
    win.show()
    win.switch_view(2)
    tv = win.tables_view
    try:
        t1 = DataTable(
            "t1",
            "Very_Long_Source_Dataset_Name_For_Elision_Test_2026.xlsx",
            ["编码", "名称", "备注"],
            [["ABC-001", "项目一", "说明A"], ["DEF-002", "项目二", "说明B"]],
            source_type="excel",
        )
        t2 = DataTable(
            "t2",
            "Second_Dataset.csv",
            ["编码", "名称", "备注"],
            [["ABC-001", "项目一", "说明B"], ["GHI-003", "项目三", "说明C"]],
            source_type="csv",
        )
        tv.add_tables([t1, t2])
        QApplication.processEvents()

        # Preview tab: title must remain readable (>= 150px) alongside action buttons
        tv.switch_sub_tab(0)
        QApplication.processEvents()
        assert tv._preview_title.width() >= 150
        _assert_no_overlap_or_clip(
            tv,
            [
                ("_preview_title", tv._preview_title),
                ("_btn_prev_cols", tv._btn_prev_cols),
                ("_btn_prev_single_dedup", tv._btn_prev_single_dedup),
                ("_preview_search", tv._preview_search),
                ("_btn_prev_col_menu", tv._btn_prev_col_menu),
                ("_preview_footer", tv._preview_footer),
                ("_btn_prev_export", tv._btn_prev_export),
            ],
            "preview_960x620",
        )

        # Dedup tab: all 3 modes, 2x3 _InlineMetricBar, and 5 sub-tabs must fit without overlap/clipping
        tv.switch_sub_tab(1)
        rep = run_multi_table_dedup([t1, t2], TableDedupConfig())
        tv.load_dedup_report(rep)
        for mode_lbl, rb in (
            ("smart", tv._rb_smart_code),
            ("col", tv._rb_column_value),
            ("row", tv._rb_whole_row),
        ):
            rb.setChecked(True)
            QApplication.processEvents()
            _assert_no_overlap_or_clip(
                tv,
                [
                    ("rb_smart", tv._rb_smart_code),
                    ("rb_col", tv._rb_column_value),
                    ("rb_row", tv._rb_whole_row),
                    ("btn_run", tv._btn_run_dedup),
                    ("col_lbl", tv._dedup_col_lbl),
                    ("col_cb", tv._dedup_col_combo),
                    ("btn_per", tv._btn_dedup_per_table),
                    ("chk_case", tv._chk_dedup_ignore_case),
                    ("chk_strip", tv._chk_dedup_strip),
                    ("chk_punct", tv._chk_dedup_ignore_punct),
                    ("chk_scan", tv._chk_dedup_scan_all),
                    ("chk_intra", tv._chk_dedup_intra),
                    ("scope", tv._dedup_scope_lbl),
                    ("search", tv._dedup_search),
                    ("filter_lbl", tv._dedup_filter_lbl),
                    ("col_menu", tv._btn_dedup_col_menu),
                    ("export", tv._btn_dedup_export),
                ]
                + [(f"metric_t_{k}", lbl) for k, lbl in tv._dedup_metric_bar._title_labels.items()]
                + [(f"metric_v_{k}", lbl) for k, lbl in tv._dedup_metric_bar._val_labels.items()],
                f"dedup_{mode_lbl}_960x620",
            )

        for key, lbl in tv._dedup_metric_bar._title_labels.items():
            assert lbl.width() >= 24, f"Metric title '{key}' crushed: width={lbl.width()}"
            assert lbl.height() >= 12
        tb = tv._dedup_result_tabs.tabBar()
        assert tb.count() == 5
        assert tb.tabRect(4).right() <= tb.width() + 2

        # Merge tab: union_dedup, union_all, join all non-overlapping
        tv.switch_sub_tab(2)
        mres = merge_tables([t1, t2], TableMergeConfig())
        tv.load_merge_result(mres)
        for idx_m in range(tv._merge_mode_combo.count()):
            tv._merge_mode_combo.setCurrentIndex(idx_m)
            QApplication.processEvents()
            mcode = str(tv._merge_mode_combo.currentData())
            _assert_no_overlap_or_clip(
                tv,
                [
                    ("mode", tv._merge_mode_combo),
                    ("align", tv._merge_align_combo),
                    ("cols", tv._btn_merge_cols),
                    ("run", tv._btn_run_merge),
                    ("join_cb", tv._merge_join_combo),
                    ("join_match", tv._merge_join_match_combo),
                    ("primary", tv._merge_primary_combo),
                    ("dedup_mode", tv._merge_dedup_mode_combo),
                    ("keep", tv._merge_keep_combo),
                    ("col_cb", tv._merge_col_combo),
                    ("per_tbl", tv._btn_merge_per_table),
                    ("c1", tv._chk_merge_add_source),
                    ("c2", tv._chk_merge_add_row_idx),
                    ("c3", tv._chk_merge_add_code),
                    ("c4", tv._chk_merge_ignore_case),
                    ("c5", tv._chk_merge_strip),
                    ("c6", tv._chk_merge_ignore_punct),
                    ("summary", tv._merge_summary_lbl),
                    ("filter_lbl", tv._merge_filter_lbl),
                    ("search", tv._merge_search),
                    ("col_menu", tv._btn_merge_col_menu),
                    ("export", tv._btn_merge_export),
                    ("add_ws", tv._btn_merge_add_workspace),
                    ("write_db", tv._btn_merge_write_db),
                ],
                f"merge_{mcode}_960x620",
            )
    finally:
        win.shutdown()
        win.deleteLater()
        QApplication.processEvents()


# ======================================================================
# 3. P0 #14: Cancellation, Reorder Invalidation, dataset_key & Whole-Row
# ======================================================================


def test_tables_view_reorder_invalidation_and_dataset_key_reset(
    isolated_ctx: AppContext,
) -> None:
    view = TablesView(isolated_ctx)
    try:
        t1 = DataTable(
            "t1",
            "Table_1",
            ["A", "B", "C"],
            [["1", "x", "short"]],
            source_type="excel",
        )
        t2 = DataTable(
            "t2",
            "Table_2",
            ["A", "B", "C"],
            [["1", "y", "much_longer_value_for_autofit_check"]],
            source_type="excel",
        )
        view.add_tables([t1, t2])
        QApplication.processEvents()

        # Hide col 0 and sort col 1 on t1, then switch to same-schema t2 -> must reset!
        hdr = view._preview_table.horizontalHeader()
        hdr.setSectionHidden(0, True)
        view._preview_table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
        QApplication.processEvents()
        assert view._preview_header_mgr is not None
        assert view._preview_header_mgr.current_sort() == (1, Qt.SortOrder.DescendingOrder)

        view._select_table_by_id("t2")
        QApplication.processEvents()
        assert view._preview_header_mgr.current_sort() == (-1, Qt.SortOrder.AscendingOrder)
        assert not hdr.isSectionHidden(0)

        # Merge then move table up -> stale merge state MUST clear
        mres = merge_tables([t1, t2], TableMergeConfig())
        view.load_merge_result(mres, snapshot=view._compute_tables_snapshot([t1, t2]))
        assert view._last_merge_result is not None

        view._table_list.setCurrentRow(1)
        view._move_selected_table(-1)
        QApplication.processEvents()
        assert [t.table_id for t in view._tables] == ["t2", "t1"]
        assert view._last_merge_result is None
        assert view._last_merge_snapshot is None
        assert view._merge_stack.currentIndex() == 0

        # Whole-row dedup distinguishes rows that match on column 0 only
        view._rb_whole_row.setChecked(True)
        cfg = view._build_dedup_config([t1, t2])
        assert cfg.mode == "column_value"
        assert cfg.key_columns["t1"] == ["A", "B", "C"]
        rep = run_multi_table_dedup([t1, t2], cfg)
        assert len(rep.cross_table_groups) == 0
    finally:
        view.shutdown()
        view.deleteLater()
        QApplication.processEvents()


def test_tables_view_cancel_check_aborts_and_unlocks_cleanly(
    isolated_ctx: AppContext,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import src.ui.tables_dedup_tab as dedup_mod
    import src.ui.tables_merge_tab as merge_mod
    import src.ui.tables_dialogs as dlg_mod

    def _slow_dedup(tables, config, parser_engine=None, cancel_check=None):
        for _ in range(100):
            if cancel_check is not None and cancel_check():
                raise InterruptedError("操作已取消")
            time.sleep(0.01)
        raise AssertionError("dedup cancel_check did not trip")

    def _slow_merge(tables, config, parser_engine=None, cancel_check=None):
        for _ in range(100):
            if cancel_check is not None and cancel_check():
                raise InterruptedError("操作已取消")
            time.sleep(0.01)
        raise AssertionError("merge cancel_check did not trip")

    def _slow_load(path_str, opts, parser_engine, cancel_check=None):
        for _ in range(100):
            if cancel_check is not None and cancel_check():
                raise InterruptedError("操作已取消")
            time.sleep(0.01)
        raise AssertionError("load cancel_check did not trip")

    monkeypatch.setattr(dedup_mod, "run_multi_table_dedup", _slow_dedup)
    monkeypatch.setattr(merge_mod, "merge_tables", _slow_merge)
    monkeypatch.setattr(dlg_mod, "load_tables_from_file", _slow_load)

    view = TablesView(isolated_ctx)
    view.resize(748, 580)
    view.show()
    try:
        t1 = DataTable("t1", "A", ["编码"], [["ABC-001"]])
        t2 = DataTable("t2", "B", ["编码"], [["ABC-001"]])
        view.add_tables([t1, t2])
        QApplication.processEvents()

        # Cancel dedup
        view.switch_sub_tab(1)
        view.run_dedup()
        QApplication.processEvents()
        assert view._btn_cancel_dedup.isVisible()
        assert not view._btn_run_dedup.isEnabled()
        view._cancel_dedup()
        assert _wait_until(lambda: not view._is_worker_running(view._dedup_worker), timeout_s=5.0)
        assert view._btn_run_dedup.isEnabled()
        assert not view._btn_cancel_dedup.isVisible()

        # Cancel merge
        view.switch_sub_tab(2)
        view.run_merge()
        QApplication.processEvents()
        assert view._btn_cancel_merge.isVisible()
        assert not view._btn_run_merge.isEnabled()
        view._cancel_merge()
        assert _wait_until(lambda: not view._is_worker_running(view._merge_worker), timeout_s=5.0)
        assert view._btn_run_merge.isEnabled()
        assert not view._btn_cancel_merge.isVisible()

        # Cancel file load
        csv_p = tmp_path / "slow.csv"
        csv_p.write_text("编码\nABC-001\n", encoding="utf-8")
        view.load_files([str(csv_p)], interactive=False)
        QApplication.processEvents()
        assert view._btn_cancel_left.isVisible()
        assert not view._btn_add_files.isEnabled()
        view._cancel_left_workers()
        assert _wait_until(lambda: not view._is_worker_running(view._load_worker), timeout_s=5.0)
        assert view._btn_add_files.isEnabled()
        assert not view._btn_cancel_left.isVisible()
    finally:
        view.shutdown()
        view.deleteLater()
        QApplication.processEvents()