"""Exercise the scheduled worker on temporary files without opening a store or sending notifications."""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch


def main():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        os.environ.update(XDG_CONFIG_HOME=d, XDG_DATA_HOME=d)
        from gnome_jobs import DATABASE, PYTHON, ROOT
        from gnome_schedule import identity, scheduled
        from price_history import History, save_snapshot

        source = root / "Телефоны.xlsx"
        links = root / "Ссылки.xlsx"
        shutil.copy(next((ROOT / "Таблицы").glob("*смартфоны*")), source)
        subprocess.run(
            [
                PYTHON,
                "-c",
                """
from openpyxl import Workbook,load_workbook
import sys
sheet=load_workbook(sys.argv[1]).active
book=Workbook()
book.active.title='Смартфоны'
book.active.append(['Артикул','Модель','М.Видео','DNS','МТС'])
for cell in sheet['C'][1:]:
    if cell.value:
        book.active.append([cell.value,None,None,None,'-'])
book.save(sys.argv[2])
""",
                source,
                links,
            ],
            check=True,
        )
        config = root / "monitoring-prices/gnome.json"
        config.parent.mkdir()
        profile = {
            "name": "Тест",
            "table": "Смартфоны",
            "template": "all",
            "root": d,
            "links": str(links),
            "stores": ["mts"],
            "daily": "09:00",
            "alert": 5,
        }
        config.write_text(json.dumps({str(source): profile}))
        assert DATABASE.parent == config.parent
        with patch("gnome_schedule.notify") as notify:
            scheduled(identity(source))
            notify.assert_called_once()
            assert "ошибок: 0" in notify.call_args.args[1]
            history = History(DATABASE, source, "Смартфоны", "all")
            assert len(history.runs()) == 1
            assert next(root.glob("*/Смартфоны/Телефоны.xlsx")).is_file()

            def record(price):
                return save_snapshot(
                    DATABASE,
                    {
                        "source": str(source),
                        "table": "Смартфоны",
                        "template": "all",
                        "records": [
                            {
                                "article": "A1",
                                "store": "mts",
                                "value": price,
                                "status": "ok",
                                "checkedAt": "2026-01-01T12:00:00+07:00",
                            }
                        ],
                    },
                    {"mts": [("Смартфоны", 2, "A1")]},
                    "done",
                )

            record(100)

            def stream(cmd, emit):
                emit({"type": "history", "run": record(95)})
                emit({"type": "summary", "errors": 0})

            with patch("gnome_jobs.stream", stream):
                scheduled(identity(source))
            assert "Снижение: 1" in notify.call_args.args[1]
            assert "A1" in notify.call_args.args[1]
            config.write_text("{}")
            scheduled(identity(source))
            assert notify.call_count == 2
        print("Scheduled collection, price alert and disabled profile OK")


if __name__ == "__main__":
    main()
