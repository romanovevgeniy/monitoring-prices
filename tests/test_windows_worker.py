"""Exercise the CLI contract used by the WinUI host, including Unicode stdin."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WindowsWorkerTests(unittest.TestCase):
    def execute(self, *args, payload=None, success=True):
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools_main.py"), *args],
            input=json.dumps(payload, ensure_ascii=False) if payload else "",
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return json.loads(result.stdout)

    def test_save_and_reject_stale_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "Наша книга.xlsx"
            shutil.copy(next((ROOT / "Таблицы").glob("*смартфоны*")), file)
            args = ["preview", "--file", str(file)]
            before = self.execute(*args)
            edits = dict(
                fingerprint=before["fingerprint"],
                edits=[dict(row=before["rows"][0]["row"], value="13 579 ₽")],
            )
            after = self.execute(*args, "--changes", "-", payload=edits)
            self.assertEqual(after["rows"][0]["base"], "13579")
            error = self.execute(*args, "--changes", "-", payload=edits, success=False)
            self.assertIn("изменена", error["error"])
            links = Path(tmp) / "Ссылки.xlsx"
            self.execute(
                "books",
                payload=dict(
                    action="create", args=dict(source=str(file), destination=str(links))
                ),
            )
            data = self.execute(
                "books",
                payload=dict(
                    action="links", args=dict(path=str(links), sheet="Смартфоны")
                ),
            )
            self.assertTrue(data["rows"])
