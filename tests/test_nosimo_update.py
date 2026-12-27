import asyncio
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import openpyxl
import nosimo


class NosimoUpdate(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "copy.xlsx"
        shutil.copy(
            next((Path(__file__).resolve().parents[1] / "Таблицы").glob("*СПБ*")),
            self.path,
        )
        self.stop = Path(folder.name) / "stop"
        self.original = self.path.read_bytes()

    def update(self, foreign=False):
        async def fake_price(client, article):
            if foreign:
                self.path.write_bytes(b"external change")
            self.stop.touch()
            return 123.45, ""

        with (
            patch.object(nosimo, "galaxystore_price", fake_price),
            patch.object(nosimo.random, "uniform", return_value=0),
            redirect_stdout(StringIO()),
        ):
            asyncio.run(
                nosimo.update(SimpleNamespace(file=self.path, stop_file=self.stop))
            )

    def test_stop_saves_partial_and_backup(self):
        self.update()
        self.assertEqual(
            next(self.path.parent.glob("Резервные копии таблиц/*")).read_bytes(),
            self.original,
        )
        t = nosimo.detect_table(self.path)
        book = openpyxl.load_workbook(self.path)
        self.assertEqual(book.active[f"{t['base_col']}{t['first_row']}"].value, 123.45)
        book.close()

    def test_preserves_concurrent_changes(self):
        with self.assertRaisesRegex(ValueError, "изменилась"):
            self.update(True)
        self.assertEqual(self.path.read_bytes(), b"external change")
