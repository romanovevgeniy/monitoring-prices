"""Shared worker invocation for interactive and scheduled Linux jobs."""

import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from gi.repository import GLib

from config import STORES
from gnome_schedule import job_lock
from price_history import History

DATABASE = Path(GLib.get_user_data_dir()) / "monitoring-prices/history.sqlite3"
ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / ".venv/bin/python"
if not PYTHON.exists():
    PYTHON = Path(sys.executable)


ENGINE = ROOT / "MonitoringPrices"
BOOKS = ROOT / "_internal/workbooks" if ENGINE.is_file() else ROOT / "Таблицы"


def worker(name):
    if ENGINE.is_file():
        return [str(ENGINE), "--tool", name]
    module = {"preview": "workbook_preview", "books": "gnome_books"}.get(name, name)
    return [str(PYTHON), str(ROOT / (module + ".py"))]


def collect(path, profile, digest, stop, emit):
    with job_lock(DATABASE.parent / "locks", path, profile):
        run_collection(path, profile, digest, stop, emit)


def run_collection(path, profile, digest, stop, emit):
    if (
        digest is not None
        and hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest
    ):
        raise ValueError("Таблица изменилась. Откройте её заново перед сбором.")
    cmd = [
        *worker("run"),
        "--json",
        "--history-db",
        str(DATABASE),
        "--file",
        path,
        "--root",
        profile["root"],
        "--stop-file",
        str(stop),
        "--template",
        profile["template"],
    ]
    if profile.get("parallel") or digest is None:
        cmd.append("--parallel")
    if profile["template"] == "all":
        if not profile["stores"]:
            raise ValueError("Выберите магазины.")
        cmd.extend(["--stores", ",".join(profile["stores"])])
        if profile["links"]:
            links = Path(profile["links"])
            if not links.is_file() or links.samefile(path):
                raise ValueError("Выберите отдельную существующую книгу ссылок.")
            cmd.extend(["--links", str(links)])
    if profile.get("retry"):
        cmd.extend(["--retry-report", profile["retry"]])
    if digest is None:
        # The scheduled process has no open preview. Recheck the file type.
        check = subprocess.run(
            [*worker("preview"), "--file", path],
            capture_output=True,
            check=False,
            text=True,
        )
        if check.returncode:
            raise ValueError("Откройте мониторинг и проверьте исходную книгу.")
        data = json.loads(check.stdout)
        keys = {col["key"] for col in data["columns"]}
        if data["table"] != profile["table"] or (
            profile["template"] == "all"
            and (data["template"] != "all" or not set(profile["stores"]) <= keys)
        ):
            raise ValueError("Изменился формат книги. Проверьте настройки мониторинга.")
        if profile.get("awake"):
            cmd = [
                "systemd-inhibit",
                "--what=idle:sleep",
                "--why=Сбор цен",
                "--mode=block",
                *cmd,
            ]
    snapshot = None

    def forward(event):
        nonlocal snapshot
        if event["type"] == "history":
            snapshot = event["run"]
        emit(event)

    stream(cmd, forward)
    threshold = profile.get("alert", 0)
    if snapshot and threshold:
        try:
            changes = History(
                DATABASE, path, profile["table"], profile["template"]
            ).alerts(snapshot, threshold)
        except (ValueError, sqlite3.Error) as exc:
            emit({"type": "notice", "message": f"Не удалось сравнить цены. {exc}"})
        else:
            if changes:
                up = sum(delta > 0 for _, _, delta, _ in changes)
                article, store, delta, base = changes[0]
                message = (
                    f"Снижение: {len(changes) - up} · рост: {up}\n"
                    f"{article} · {STORES.get(store, store)} · {delta * 100 / base:+.1f} %"
                )
                emit({"type": "changes", "message": message})


def stream(cmd, emit):
    last = ""
    with subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    ) as proc:
        for line in proc.stdout:
            if line.startswith("@@"):
                try:
                    event = json.loads(line[2:])
                except ValueError:
                    continue
                if isinstance(event, dict):
                    emit(event)
            elif line.strip():
                last = line.strip()
    if proc.returncode:
        raise RuntimeError(last or f"Код завершения {proc.returncode}")
