import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import openpyxl

from collection_slots import collection_slot


class ParallelCollectionTests(unittest.TestCase):
    def test_reservations(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with collection_slot(root, ["a.xlsx", "links.xlsx"]) as a:
                self.assertEqual(a, 0)
                for path in ("a.xlsx", "links.xlsx"):
                    with self.assertRaisesRegex(RuntimeError, "используется"):
                        with collection_slot(root, [path]):
                            self.fail("duplicate resource")
                with collection_slot(root, ["b.xlsx"]) as b:
                    self.assertEqual(b, 1)
                    with self.assertRaisesRegex(RuntimeError, "два мониторинга"):
                        with collection_slot(root, ["c.xlsx"]):
                            self.fail("third slot")
            with collection_slot(root, ["a.xlsx"]) as a:
                self.assertEqual(a, 0)

    def test_two_processes_same_category(self):
        # Synchronize after both workers have acquired slots, using no real sites.
        script = """
import asyncio, sys
from pathlib import Path
import run
from stores import Result
run.ROOT = root = Path(sys.argv[1])
index = int(sys.argv[2])
sys.argv = ['run', *sys.argv[3:]]
run.JSON_EVENTS = True
run.DELAY = {'http': (0, 0)}
async def fetch(*args):
    (root / f'{index}.ready').touch()
    for _ in range(200):
        if (root / f'{1-index}.ready').exists():
            return Result(110 + index)
        await asyncio.sleep(.05)
    raise RuntimeError('no concurrent worker')
async def screenshot(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.touch()
run.fetch = fetch
run.screenshot = screenshot
run.RETRY_ROUNDS = 0
asyncio.run(run.main(run.parse_args()))
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "history.sqlite3"
            workers = []
            for i in range(2):
                source = root / f"Книга {i}.xlsx"
                links = root / f"Ссылки {i}.xlsx"
                book = openpyxl.Workbook()
                book.active.append(["Наименование", "Артикул", "МТС", "НОСИМО", "М.Видео", "DNS", "Nbcom"])
                book.active.append(["Телефон", "A", 100, 200])
                book.save(source)
                book = openpyxl.Workbook()
                book.active.title = "Смартфоны"
                book.active.append(["Артикул", "Модель", "М.Видео", "DNS", "МТС"])
                book.active.append(["A", None, None, None, "https://example.org"])
                book.save(links)
                workers.append(subprocess.Popen([
                    sys.executable, "-X", "utf8", "-c", script, tmp, str(i),
                    "--root", tmp, "--file", str(source), "--links", str(links),
                    "--stores", "mts", "--parallel", "--history-db", str(database), "--json",
                ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8"))
            outputs = [p.communicate(timeout=45)[0] for p in workers]
            for i, (p, output) in enumerate(zip(workers, outputs)):
                self.assertEqual(p.returncode, 0, output)
                events = [json.loads(line[2:]) for line in output.splitlines() if line.startswith("@@")]
                self.assertFalse([e for e in events if e["type"] == "notice"], output)
                report = next(e["path"] for e in events if e["type"] == "saved")
                self.assertEqual(openpyxl.load_workbook(report).active["C2"].value, 110 + i, output)
            self.assertEqual(len(list(root.rglob("*.png"))), 2)
            self.assertEqual(len(list(root.rglob("*.csv"))), 2)
            db = sqlite3.connect(database)
            self.assertEqual(db.execute("SELECT COUNT(DISTINCT source) FROM runs").fetchone()[0], 2)
            db.close()
