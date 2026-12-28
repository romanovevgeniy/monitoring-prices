import sqlite3
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from history_backup import backup, copies, restore
from price_history import History, save_snapshot


class BackupTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "ТВ.xlsx"
        self.db = self.source.parent / "history.sqlite3"
        self.history = History(self.db, self.source, "ТВ", "all")
        self.record()

    def record(self):
        save_snapshot(
            self.db,
            {
                "source": str(self.source),
                "table": "ТВ",
                "template": "all",
                "records": [
                    {
                        "article": "A",
                        "store": "dns",
                        "status": "ok",
                        "checkedAt": "2026-01-01T12:00:00+07:00",
                        "value": 100,
                    }
                ],
            },
            {"dns": [("ТВ", 3, "A")]},
            "done",
        )

    def test_undo(self):
        saved = backup(self.db)
        self.record()
        previous = restore(self.db, saved)
        self.assertEqual(len(self.history.runs()), 1)
        restore(self.db, previous)
        self.assertEqual(len(self.history.runs()), 2)

    def test_corruption_recovery(self):
        saved = backup(self.db)
        self.db.write_bytes(b"broken")
        previous = restore(self.db, saved)
        self.assertEqual(previous.read_bytes(), b"broken")
        self.assertEqual(len(self.history.runs()), 1)

    def test_invalid_backup_does_not_replace_database(self):
        saved = backup(self.db)
        before = self.db.read_bytes()
        saved.write_bytes(b"broken")
        with self.assertRaises(sqlite3.DatabaseError):
            restore(self.db, saved)
        self.assertEqual(self.db.read_bytes(), before)

    def test_failure_keeps_previous_daily_copy(self):
        saved = backup(self.db)
        before = saved.read_bytes()
        self.record()
        with patch("history_backup.validate", side_effect=ValueError("bad")):
            with self.assertRaises(ValueError):
                backup(self.db)
        self.assertEqual(saved.read_bytes(), before)

    def test_rotation_and_same_day(self):
        first = date(2026, 1, 1)
        for i in range(9):
            backup(self.db, first + timedelta(days=i))
        self.record()
        newest = backup(self.db, first + timedelta(days=8))
        self.assertEqual(len(copies(self.db)), 7)
        self.assertEqual(copies(self.db)[0], newest)
        self.assertEqual(copies(self.db)[-1].name, "daily-2026-01-03.sqlite3")
        self.db.unlink()
        restore(self.db, newest)
        self.assertEqual(len(self.history.runs()), 2)

    def test_replaced_copy_needs_new_confirmation(self):
        saved = backup(self.db)
        expected = saved.stat()
        self.record()
        backup(self.db)
        with self.assertRaisesRegex(ValueError, "обновилась"):
            restore(self.db, saved, expected)
        self.assertEqual(len(self.history.runs()), 2)
