"""Exercise an installed WinUI worker and remove only the temporary test task."""
from datetime import date
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from openpyxl import Workbook

home = Path(sys.argv[1])
tools = home / "tools" / "monitoring-tools.exe"


def schedule(action, payload=None):
    p = subprocess.run([tools, "schedule", action], input=json.dumps(payload), capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    if p.returncode:
        raise RuntimeError(p.stderr)
    return json.loads(p.stdout)


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    jobs = []
    for index in range(2):
        source = root / f"Книга {index}.xlsx"
        links = root / f"Ссылки {index}.xlsx"
        shutil.copy(next((home / "_internal" / "Таблицы").glob("*смартфоны*")), source)
        book = Workbook()
        book.active.title = "Смартфоны"
        book.active.append(["Артикул", "Модель", "М.Видео", "DNS", "МТС"])
        book.save(links)
        jobs.append(dict(source=str(source), links=str(links), folder=str(root), keys=["mts"],
                         template="all", table="Смартфоны", awake=False))
    # Do not allow a calendar trigger to fire while the test is running.
    days = [(date.today().weekday() + offset) % 7 for offset in (2, 4)]
    plan = schedule("save", dict(jobs=jobs, enabled=True, start=540, end=600, interval=30, days=days))
    name = "MonitoringPrices-" + plan["id"]
    try:
        subprocess.run(["schtasks.exe", "/Query", "/TN", name], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["schtasks.exe", "/Run", "/TN", name], check=True)
        deadline = time.monotonic() + 100
        while True:
            saved = next(item for item in schedule("list") if item["id"] == plan["id"])
            if "Ошибок:" in saved["last"] or "Ошибка ·" in saved["last"]:
                break
            if time.monotonic() >= deadline:
                subprocess.run(["schtasks.exe", "/Query", "/TN", name, "/V", "/FO", "LIST"])
                raise TimeoutError("Планировщик не завершил сбор: " + saved["last"])
            time.sleep(2)
        print(saved["last"])
        assert saved["last"].count("Ошибок: 0") == 2
        for job in jobs:
            assert list(root.glob("*/Смартфоны/" + Path(job["source"]).name))
        schedule("save", dict(plan, enabled=False))
        assert not next(item for item in schedule("list") if item["id"] == plan["id"])["enabled"]
    finally:
        schedule("delete", plan)
    assert subprocess.run(["schtasks.exe", "/Query", "/TN", name], capture_output=True).returncode
    print("Weekly Windows schedule, two reports, disable and delete OK")
