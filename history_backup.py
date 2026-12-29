"""Verified SQLite snapshots and explicit recovery for GNOME."""

import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import date, datetime
from pathlib import Path


@contextmanager
def history_lock(path):
    """Coordinate writers and atomic replacements across worker processes."""

    with Path(str(path) + ".lock").open("a") as lock:
        deadline = time.monotonic() + 5
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (PermissionError, BlockingIOError):
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        "История занята. Повторите операцию после сбора."
                    ) from None
                time.sleep(0.05)
        yield


def folder(database):
    return database.parent / (database.name + ".backups")


def copies(database):
    return sorted(folder(database).glob("daily-????-??-??.sqlite3"), reverse=True)


def validate(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Нарушена целостность истории.")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Найдены цены без соответствующих запусков.")
    db.execute("SELECT id,source,category,template,finished,state FROM runs LIMIT 0")
    db.execute("SELECT run_id,article,store,status,kopecks,checked FROM prices LIMIT 0")
    if not db.execute("SELECT 1 FROM runs LIMIT 1").fetchone():
        raise ValueError("В резервной копии нет запусков.")


def copy_checked(source, destination):
    deadline = time.monotonic() + 30

    def progress(status, remaining, total):
        if status != sqlite3.SQLITE_DONE and time.monotonic() > deadline:
            raise TimeoutError("Не удалось завершить копирование истории за 30 секунд.")

    uri = source.resolve().as_uri() + "?mode=ro"
    with (
        closing(sqlite3.connect(uri, uri=True)) as reader,
        closing(sqlite3.connect(destination)) as target,
    ):
        reader.backup(target, pages=256, progress=progress)
        validate(target)
    with destination.open("r+b") as content:
        os.fsync(content.fileno())


def backup(database, day=None):
    database = Path(database)
    storage = folder(database)
    storage.mkdir(parents=True, exist_ok=True, mode=0o700)
    with history_lock(database), tempfile.TemporaryDirectory(dir=storage) as tmp:
        staged = Path(tmp) / "checked.sqlite3"
        copy_checked(database, staged)
        final = storage / f"daily-{(day or date.today()).isoformat()}.sqlite3"
        staged.replace(final)
        for old in copies(database)[7:]:
            old.unlink()
        return final


def restore(database, selected, expected=None):
    database = Path(database)
    storage = folder(database)
    if selected.parent != storage or selected.is_symlink() or not selected.is_file():
        raise ValueError("Выберите существующую резервную копию истории.")
    with (
        history_lock(database),
        tempfile.TemporaryDirectory(dir=database.parent) as tmp,
    ):
        staged = Path(tmp) / "checked.sqlite3"
        if expected is not None and not os.path.samestat(expected, selected.stat()):
            raise ValueError(
                "Копия обновилась. Откройте список заново и выберите нужную версию."
            )
        copy_checked(selected, staged)
        if any(
            Path(str(database) + suffix).exists()
            for suffix in ("-wal", "-shm", "-journal")
        ):
            raise ValueError(
                "У базы открыт журнал SQLite. Завершите сбор и откройте историю для восстановления журнала."
            )
        previous = None
        if database.exists():
            # Preserve even a damaged file without asking SQLite to open it.
            previous = storage / f"before-{datetime.now():%Y-%m-%d-%H%M%S-%f}.sqlite3"
            preserved = Path(tmp) / "previous.sqlite3"
            with database.open("rb") as source, preserved.open("xb") as target:
                shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())
            preserved.replace(previous)
        staged.replace(database)
        return previous
