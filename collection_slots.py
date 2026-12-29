"""Cross-process reservations shared by interactive and scheduled collections."""
from contextlib import contextmanager, ExitStack
import hashlib
import os
from pathlib import Path


def reserve(stack, directory, key):
    handle = stack.enter_context((directory / (key + ".lock")).open("a+b"))
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (PermissionError, BlockingIOError):
        handle.close()
        return False
    return True


@contextmanager
def collection_slot(directory, resources):
    directory.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        paths = {os.path.normcase(str(Path(p).expanduser().resolve())) for p in resources}
        for path in sorted(paths):
            key = hashlib.sha256(os.fsencode(path)).hexdigest()
            if not reserve(stack, directory, key):
                raise RuntimeError("Исходная книга, отчёт или файл ссылок уже используется другим сбором.")
        for slot in range(2):
            if reserve(stack, directory, f"slot-{slot}"):
                yield slot
                return
        raise RuntimeError("Уже выполняются два мониторинга.")


async def pace_store(directory, store, interval):
    """Space out starts across workers without holding a lock during network I/O."""
    import asyncio
    import time

    if interval <= 0:
        return
    stamp = directory / f"last-{store}"
    while True:
        delay = 0.05
        with ExitStack() as stack:
            if reserve(stack, directory, f"store-{store}"):
                now = time.monotonic()
                try:
                    elapsed = now - float(stamp.read_text())
                except (FileNotFoundError, ValueError):
                    elapsed = interval
                if elapsed < 0 or elapsed >= interval:
                    stamp.write_text(str(now))
                    return
                delay = interval - elapsed
        await asyncio.sleep(delay)
