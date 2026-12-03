"""Unit and headless UI tests for v2.2.0 DB naming, splitter config, WAL-safe rename, and dialogs."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog

from src.core.config import AppConfig, ConfigManager
from src.core.database import DatabaseError, DatabaseRepository
from src.core.models import DataRecord
from src.ui.app_context import AppContext
from src.ui.db_dialogs import CreateDatabaseDialog, RenameDatabaseDialog


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-db-mgmt", "-platform", "offscreen"])
    assert isinstance(app, QApplication)
    return app


def _make_record(code: str) -> DataRecord:
    prefix, _, number = code.partition("-")
    return DataRecord(
        canonical_code=code,
        prefix=prefix,
        number=number,
        raw_code=code,
        raw_text=f"{code}.mp4",
        file_name=f"{code}.mp4",
        full_path=f"D:/archive/{code}.mp4",
        source_name="batch.txt",
        source_type="txt",
        file_ext=".mp4",
    )


class TestConfigDbNamingAndSplitters:
    def test_display_names_defaults_and_managed_paths(self, tmp_path: Path) -> None:
        mgr = ConfigManager(data_dir=tmp_path)
        managed_dir = mgr.get_managed_db_dir()
        assert managed_dir == (tmp_path / "databases").resolve()

        default_db = managed_dir / "default.db"
        work_db = managed_dir / "work.sqlite3"
        ext_db = tmp_path / "external" / "extra.sqlite"
        raw_file = tmp_path / "external" / "notes.dat"

        assert mgr.get_db_display_name(":memory:") == "内存数据库"
        assert mgr.get_db_display_name(default_db) == "默认总库"
        assert mgr.get_db_display_name(work_db) == "work"
        assert mgr.get_db_display_name(ext_db) == "extra"
        assert mgr.get_db_display_name(raw_file) == "notes.dat"

        assert mgr.is_managed_db_path(default_db) is True
        assert mgr.is_managed_db_path(managed_dir / "nested" / "sub.db") is False
        assert mgr.is_managed_db_path(ext_db) is False
        assert mgr.is_managed_db_path(":memory:") is False
        assert mgr.is_managed_db_path(r"\\server\share\lib.db") is False

    def test_custom_display_names_persistence_and_portable_resolution(
        self, tmp_path: Path
    ) -> None:
        drive_e = tmp_path / "drive_e" / "app"
        data_e = drive_e / "user_data"
        data_e.mkdir(parents=True)
        (drive_e / "portable.flag").write_text("1", encoding="utf-8")

        mgr = ConfigManager(data_dir=data_e)
        managed_default = mgr.get_managed_db_dir() / "default.db"
        ext_db = (tmp_path / "shared" / "SharedLib.db").resolve()

        mgr.set_db_display_name(managed_default, "主归档库")
        mgr.set_db_display_name(ext_db, "外挂库")
        assert mgr.get_db_display_name(managed_default) == "主归档库"
        # Windows normcase lookup check
        if os.name == "nt":
            alt_case = Path(str(ext_db).lower())
            assert mgr.get_db_display_name(alt_case) == "外挂库"
        mgr.save()

        raw_saved = json.loads((data_e / "config.json").read_text(encoding="utf-8"))
        assert raw_saved["db_display_names"]["databases/default.db"] == "主归档库"

        # Move portable directory to another location
        drive_f = tmp_path / "drive_f" / "app"
        data_f = drive_f / "user_data"
        data_f.mkdir(parents=True)
        (drive_f / "portable.flag").write_text("1", encoding="utf-8")
        (data_f / "config.json").write_text(
            (data_e / "config.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )

        moved = ConfigManager(data_dir=data_f)
        moved_default = moved.get_managed_db_dir() / "default.db"
        assert moved.get_db_display_name(moved_default) == "主归档库"
        assert moved.get_db_display_name(ext_db) == "外挂库"

        # Clearing alias reverts default.db back to 默认总库
        moved.set_db_display_name(moved_default, "")
        assert moved.get_db_display_name(moved_default) == "默认总库"

    def test_validate_and_sanitize_db_filename(self) -> None:
        # Valid names (including single suffix stripping to prevent foo.db.db)
        for valid in ("my_archive", "  trimmed  ", "项目A.db", "lib.sqlite", "data.sqlite3", "a" * 120):
            ok, err = ConfigManager.validate_db_filename(valid)
            assert ok is True, f"Expected {valid!r} valid, got {err!r}"

        assert ConfigManager.sanitize_db_filename("foo.db") == "foo"
        assert ConfigManager.sanitize_db_filename("foo.SQLITE3") == "foo"
        assert ConfigManager.sanitize_db_filename("foo/bar:baz ") == "foo_bar_baz"
        assert ConfigManager.sanitize_db_filename("CON.db") == "db_CON"

        # Rejected names
        invalid_cases = [
            "",
            "   ",
            ".db",
            ".",
            "..",
            "foo.",
            "foo..db",
            "foo .db",
            "CON",
            "CON.db",
            "con.foo.db",
            "LPT9.sqlite3",
            "nul",
            "a<b",
            "a>b",
            'a"b',
            "a/b",
            r"a\b",
            "a|b",
            "a?b",
            "a*b",
            "a:b",
            "bad\x07name",
            "a" * 121,
        ]
        for bad in invalid_cases:
            ok, _ = ConfigManager.validate_db_filename(bad)
            assert ok is False, f"Expected {bad!r} to be rejected"

        # foo.db.db strips one .db -> stem foo.db (allowed; not foo.db.db.db)
        assert ConfigManager.sanitize_db_filename("foo.db.db") == "foo.db"

    def test_update_db_path_references_preserves_recent_order(self, tmp_path: Path) -> None:
        mgr = ConfigManager(data_dir=tmp_path)
        db1 = (mgr.get_managed_db_dir() / "one.db").resolve()
        db2 = (mgr.get_managed_db_dir() / "two.db").resolve()
        db3 = (mgr.get_managed_db_dir() / "three.db").resolve()
        db2_renamed = (mgr.get_managed_db_dir() / "two_new.db").resolve()

        mgr.add_recent_db(db3, set_current=True)
        mgr.add_recent_db(db2, set_current=True)
        mgr.add_recent_db(db1, set_current=False)
        # Order: [db1, db2, db3], current is db2
        mgr.set_db_display_name(db2, "二号库")
        mgr.update_db_path_references(db2, db2_renamed)

        assert mgr.config.recent_db_paths == [str(db1), str(db2_renamed), str(db3)]
        assert mgr.config.current_db_path == str(db2_renamed)
        assert mgr.get_db_display_name(db2_renamed) == "二号库"

    def test_splitter_states_bounds_and_persistence(self, tmp_path: Path) -> None:
        cfg = AppConfig.from_dict(
            {
                "splitter_states": {
                    "tables_main": [True, float("nan"), -25, 244, 999999],
                    "compare_mode_a": [150, 480],
                    "too_short": [200],
                    "": [100, 200],
                    "bad_type": "not_a_list",
                }
            }
        )
        assert cfg.splitter_states == {
            "tables_main": [0, 244, 20000],
            "compare_mode_a": [150, 480],
        }

        mgr = ConfigManager(data_dir=tmp_path)
        mgr.set_splitter_sizes("tables_main", [260, 840])
        mgr.save()

        reloaded = ConfigManager(data_dir=tmp_path)
        assert reloaded.get_splitter_sizes("tables_main") == [260, 840]
        assert reloaded.get_splitter_sizes("missing") is None


class TestDatabaseRenameWalAndBackups:
    def test_wal_safe_rename_moves_sidecars_and_backups(self, tmp_path: Path) -> None:
        old_db = tmp_path / "alpha.db"
        new_db = tmp_path / "beta.db"
        with DatabaseRepository(old_db, auto_backup=True) as repo:
            repo.add_record(_make_record("ABC-001"))
            bak = repo.create_backup("manual")
            assert bak is not None and bak.is_file()

            # Force lingering -wal/-shm bytes while open in WAL mode
            repo.add_record(_make_record("ABC-002"))
            final_path = repo.rename_database_file(new_db)

            assert final_path == new_db.resolve()
            assert repo.db_path == str(new_db.resolve())
            assert new_db.is_file()
            assert not old_db.exists()
            assert not Path(f"{old_db}-wal").exists()
            assert not Path(f"{old_db}-shm").exists()
            assert repo.count_records() == 2

            migrated_baks = repo.list_backups()
            assert len(migrated_baks) == 1
            assert migrated_baks[0].name.startswith("beta_")
            assert not bak.exists()

    def test_case_only_rename_ntfs_and_backup_prefix(self, tmp_path: Path) -> None:
        work_db = tmp_path / "work.db"
        upper_db = tmp_path / "Work.db"
        with DatabaseRepository(work_db, auto_backup=True) as repo:
            repo.add_record(_make_record("CASE-100"))
            bak = repo.create_backup("manual")
            assert bak is not None

            final_path = repo.rename_database_file(upper_db)
            assert final_path.name == "Work.db"
            actual_names = {p.name for p in tmp_path.iterdir()}
            assert "Work.db" in actual_names
            assert "work.db" not in actual_names
            assert repo.count_records() == 1

            baks = repo.list_backups()
            assert len(baks) == 1
            assert baks[0].name.startswith("Work_")

    def test_rename_collision_and_rollback_keeps_connection_open(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_a = tmp_path / "a.db"
        db_b = tmp_path / "b.db"
        db_b.write_text("existing", encoding="utf-8")

        with DatabaseRepository(db_a, auto_backup=False) as repo:
            repo.add_record(_make_record("SAFE-001"))
            with pytest.raises(DatabaseError):
                repo.rename_database_file(db_b)
            assert repo.count_records() == 1

            # Simulate OSError during move and verify connection reopens on db_a
            def _fail_move(_src: Path, _dst: Path) -> None:
                raise OSError("simulated lock")

            monkeypatch.setattr(repo, "_move_path", _fail_move)
            with pytest.raises(DatabaseError):
                repo.rename_database_file(tmp_path / "c.db")
            assert repo.db_path == str(db_a.resolve())
            assert repo.count_records() == 1

    def test_memory_db_rename_rejected(self) -> None:
        with DatabaseRepository(":memory:", auto_backup=False) as repo:
            with pytest.raises(DatabaseError):
                repo.rename_database_file("other.db")


class TestAppContextAndDialogs:
    def test_app_context_create_and_rename_managed_vs_external(
        self, tmp_path: Path, qapp: QApplication
    ) -> None:
        mgr = ConfigManager(data_dir=tmp_path / "app_data")
        ctx = AppContext(config_manager=mgr)
        events: list[str] = []
        ctx.db_about_to_switch.connect(lambda: events.append("about"))
        ctx.db_switched.connect(lambda p: events.append(f"switched:{Path(p).name}"))
        ctx.db_renamed.connect(lambda p: events.append(f"renamed:{Path(p).name}"))

        try:
            managed_a = mgr.get_managed_db_dir() / "alpha.db"
            ctx.create_database(managed_a, display_name="阿尔法库")
            assert ctx.get_db_display_name() == "阿尔法库"
            events.clear()

            # Valid managed rename -> on-disk rename + db_about_to_switch/db_switched
            final_path, on_disk = ctx.rename_database("beta_lib")
            assert on_disk is True
            assert Path(final_path).name == "beta_lib.db"
            assert ctx.get_db_display_name() == "beta_lib"
            assert events == ["about", "switched:beta_lib.db"]
            events.clear()

            # NTFS case-only rename -> on-disk rename
            final_case, on_disk_case = ctx.rename_database("Beta_Lib")
            assert on_disk_case is True
            assert Path(final_case).name == "Beta_Lib.db"
            assert events == ["about", "switched:Beta_Lib.db"]
            events.clear()

            # Invalid filename chars on managed DB -> alias-only fallback (no db_about_to_switch)
            alias_path, on_disk_alias = ctx.rename_database("Beta:2026")
            assert on_disk_alias is False
            assert Path(alias_path).name == "Beta_Lib.db"
            assert ctx.get_db_display_name() == "Beta:2026"
            assert events == ["renamed:Beta_Lib.db"]
            events.clear()

            # Collision on managed DB -> alias-only fallback
            other_managed = mgr.get_managed_db_dir() / "taken.db"
            sqlite3.connect(str(other_managed)).close()
            _, on_disk_coll = ctx.rename_database("taken")
            assert on_disk_coll is False
            assert ctx.get_db_display_name() == "taken"
            assert events == ["renamed:Beta_Lib.db"]
            events.clear()

            # External DB -> alias-only fallback
            ext_db = tmp_path / "external_dir" / "ext.db"
            ctx.create_database(ext_db)
            events.clear()
            ext_res, ext_on_disk = ctx.rename_database("外部显示名")
            assert ext_on_disk is False
            assert Path(ext_res) == ext_db.resolve()
            assert ctx.get_db_display_name() == "外部显示名"
            assert events == ["renamed:ext.db"]
        finally:
            ctx.close()

    def test_create_and_rename_dialogs(
        self, tmp_path: Path, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mgr = ConfigManager(data_dir=tmp_path / "dlg_data")
        existing = mgr.get_managed_db_dir() / "taken.db"
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_text("", encoding="utf-8")

        dlg = CreateDatabaseDialog(mgr)
        try:
            assert dlg.windowTitle() == "新建数据库"
            # Empty name blocked
            dlg._on_accept()
            assert dlg.result() == 0
            assert dlg._error_label.isHidden() is False

            # Reserved name blocked
            dlg._name_edit.setText("CON")
            dlg._on_accept()
            assert dlg.result() == 0
            assert dlg._error_label.isHidden() is False

            # Existing file blocked
            dlg._name_edit.setText("taken")
            dlg._on_accept()
            assert dlg.result() == 0
            assert dlg._error_label.isHidden() is False

            # Suffix stripping prevents foo.db.db
            dlg._name_edit.setText("project_x.db")
            assert dlg.db_path == (mgr.get_managed_db_dir() / "project_x.db").resolve()
            dlg._on_accept()
            assert dlg.result() == 1
            assert dlg.db_path == (mgr.get_managed_db_dir() / "project_x.db").resolve()
            assert dlg.display_name == "project_x"
        finally:
            dlg.close()

        # Custom location button
        custom_target = tmp_path / "custom_dir" / "chosen.sqlite"
        dlg2 = CreateDatabaseDialog(mgr)
        try:
            monkeypatch.setattr(
                QFileDialog,
                "getSaveFileName",
                lambda *args, **kwargs: (str(custom_target), "SQLite"),
            )
            dlg2._on_choose_location()
            assert dlg2.db_path == custom_target.resolve()
            assert dlg2.display_name == "chosen"
            dlg2._on_accept()
            assert dlg2.result() == 1
        finally:
            dlg2.close()

        # RenameDatabaseDialog
        rdlg = RenameDatabaseDialog("旧名称")
        try:
            assert rdlg.windowTitle() == "重命名数据库"
            assert rdlg.new_name == "旧名称"
            rdlg._name_edit.setText("   ")
            rdlg._on_accept()
            assert rdlg.result() == 0
            assert rdlg._error_label.isHidden() is False

            rdlg._name_edit.setText("新名称")
            rdlg._on_accept()
            assert rdlg.result() == 1
            assert rdlg.new_name == "新名称"
        finally:
            rdlg.close()
