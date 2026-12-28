import argparse
import unittest
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

import openpyxl

import run
from collection_checkpoint import Checkpoint
from price_history import History
from result_quality import failure_message, read_report
from stores import Result


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "phones.xlsx"
        self.db = self.root / "history.sqlite3"
        book = openpyxl.Workbook()
        book.active.append(
            ["Наименование", "Артикул", "МТС", "НОСИМО", "М.Видео", "DNS", "Nbcom"]
        )
        book.active.append(["Телефон", "A", 100, 200])
        book.active.append(["Телефон", "B", 110, 220])
        book.save(self.source)
        book.close()
        self.jobs = {
            "mts": [
                ("Смартфоны", 2, "A", "https://example.org/a", 100, "Телефон"),
                ("Смартфоны", 3, "B", "https://example.org/b", 110, "Телефон"),
            ]
        }
        self.args = argparse.Namespace(
            file=str(self.source),
            history_db=str(self.db),
            root=str(self.root / "out"),
            out=None,
            template="all",
            tables=None,
            stores=["mts"],
            articles=None,
            limit=None,
            no_links_refresh=True,
            retry_report=None,
            links=None,
            legacy_links=None,
            stop_file=None,
        )

    def checkpoint(self, template="all"):
        return Checkpoint(self.db, self.source, template, self.jobs, self.args.root)

    def test_changes_invalidate(self):
        stamp = datetime.now().astimezone().isoformat()
        self.checkpoint().save("mts", 2, Result(130), stamp)
        self.assertIsNone(self.checkpoint("tv-spb").read("mts", 2))
        self.checkpoint().save("mts", 2, Result(130), stamp)
        self.jobs["mts"].pop()
        self.assertIsNone(self.checkpoint().read("mts", 2))
        self.checkpoint().save("mts", 2, Result(130), stamp)
        self.source.write_bytes(b"new workbook")
        self.assertIsNone(self.checkpoint().read("mts", 2))

    def test_invalid_cache_is_ignored(self):
        self.checkpoint().path.write_text("{broken")
        self.assertIsNone(self.checkpoint().read("mts", 2))
        self.checkpoint().save("mts", 2, Result(130), "2000-01-01T12:00:00+00:00")
        self.assertIsNone(self.checkpoint().read("mts", 2))

    async def test_restart_rechecks_only_failure(self):
        @asynccontextmanager
        async def no_browser():
            yield None

        fetch = AsyncMock(
            side_effect=[
                Result(120),
                ConnectionError("Network is unreachable"),
                Result(130),
            ]
        )
        with (
            patch.object(run, "load_all_links", return_value={}),
            patch.object(run, "build_jobs", return_value=self.jobs),
            patch.object(run, "async_playwright", no_browser),
            patch.object(run, "screenshot", new=AsyncMock()),
            patch.object(run, "fetch", fetch),
            patch.object(run, "DELAY", {"http": (0, 0)}),
            patch.object(run, "RETRY_ROUNDS", 0),
            patch.object(run, "emit") as emit,
        ):
            with patch.object(
                run, "write_table", side_effect=OSError("simulated failure")
            ):
                with self.assertRaises(OSError):
                    await run.main(self.args)
            original = self.checkpoint().read("mts", 2)[1]
            self.assertIsNone(self.checkpoint().read("mts", 3))
            await run.main(self.args)
        emit.assert_any_call("resumed", count=1)
        self.assertEqual(fetch.await_count, 3)
        self.assertEqual(fetch.await_args.args[3], "B")
        self.assertFalse(self.checkpoint().path.exists())
        self.assertEqual(
            len(History(self.db, self.source, "Смартфоны", "all").runs()), 1
        )
        dest = next((self.root / "out").glob("*/Смартфоны/*.xlsx"))
        records = {
            r["article"]: r for r in read_report(dest)["records"] if r["store"] == "mts"
        }
        self.assertEqual(records["A"]["checkedAt"], original)
        self.assertEqual(records["A"]["value"], 120)
        self.assertEqual(records["B"]["value"], 130)

    def test_network_diagnosis(self):
        self.assertEqual(
            failure_message("net::ERR_INTERNET_DISCONNECTED")["code"], "offline"
        )
        self.assertEqual(
            failure_message("ConnectError: Temporary failure in name resolution")[
                "code"
            ],
            "resolution",
        )
        self.assertEqual(failure_message("ConnectTimeout")["code"], "timeout")
        self.assertNotEqual(
            failure_message("DNS: ссылка на другой товар")["code"], "network"
        )
