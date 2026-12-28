"""Per-workbook systemd user timers. No shell or workbook paths in units."""

import fcntl
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def identity(path):
    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:24]


def units(key, at):
    if not re.fullmatch("[0-9a-f]{24}", key) or not TIME.fullmatch(at):
        raise ValueError("Укажите время сбора в формате ЧЧ:ММ.")
    script = str(Path(__file__).resolve())
    if "\n" in script or "\r" in script:
        raise ValueError("Путь к программе содержит перенос строки.")
    script = (
        script.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("%", "%%")
        .replace("$", "$$")
    )
    service = f"""[Unit]
Description=Price monitoring {key}

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 "{script}" {key}
TimeoutStartSec=4h
"""
    timer = f"""[Unit]
Description=Daily price monitoring {key}

[Timer]
OnCalendar=*-*-* {at}:00
AccuracySec=1min
Persistent=false

[Install]
WantedBy=timers.target
"""
    return service, timer


def systemctl(*args):
    result = subprocess.run(
        ["systemctl", "--user", *args],
        text=True,
        capture_output=True,
        check=False,
        timeout=12,
    )
    if result.returncode:
        raise RuntimeError(
            "Не удалось настроить таймер systemd. " + result.stderr.strip()
        )


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            tmp.write(content)
            tmp.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def configure(directory, path, at):
    key = identity(path)
    name = "monitoring-prices-" + key
    service = directory / (name + ".service")
    timer = directory / (name + ".timer")
    if not at and not (timer.exists() or service.exists()):
        return
    if at:
        contents = units(key, at)
    previous = {
        file: file.read_bytes() if file.exists() else None for file in (service, timer)
    }
    try:
        if at:
            for file, text in zip((service, timer), contents):
                atomic_write(file, text.encode())
            systemctl("daemon-reload")
            systemctl("enable", timer.name)
            systemctl("restart", timer.name)
        else:
            if timer.exists():
                systemctl("disable", "--now", timer.name)
            timer.unlink(missing_ok=True)
            service.unlink(missing_ok=True)
            systemctl("daemon-reload")
    except Exception as error:
        try:
            if previous[timer] is None and timer.exists():
                systemctl("disable", "--now", timer.name)
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            pass
        for file, old in previous.items():
            if old is None:
                file.unlink(missing_ok=True)
            else:
                atomic_write(file, old)
        try:
            systemctl("daemon-reload")
            if previous[timer] is not None:
                systemctl("enable", timer.name)
                systemctl("restart", timer.name)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as restore:
            raise RuntimeError(
                f"{error}\nПроверьте состояние {timer.name}. {restore}"
            ) from error
        raise


def save_profiles(file, old, new):
    changes = [
        p
        for p in old.keys() | new.keys()
        if old.get(p, {}).get("daily") != new.get(p, {}).get("daily")
    ]
    directory = file.parent.parent / "systemd/user"
    applied = []
    try:
        for path in changes:
            configure(directory, path, new.get(path, {}).get("daily"))
            applied.append(path)
        atomic_write(file, json.dumps(new, ensure_ascii=False, indent=2).encode())
    except Exception:
        for path in reversed(applied):
            configure(directory, path, old.get(path, {}).get("daily"))
        raise


@contextmanager
def job_lock(directory, path, profile):
    """Serialize jobs that share the source, browser profile or links file."""
    from contextlib import ExitStack

    directory.mkdir(parents=True, exist_ok=True)
    resources = {identity(Path(path).resolve())}
    if profile.get("template") == "all":
        resources.add("chrome")
        if profile.get("links"):
            resources.add(identity(Path(profile["links"]).resolve()))
    with ExitStack() as stack:
        for key in sorted(resources):
            file = stack.enter_context((directory / (key + ".lock")).open("a"))
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError(
                    "Книга или профиль Chrome уже используется другим сбором."
                ) from None
        yield


def notify(title, message):
    try:
        subprocess.run(
            [
                "notify-send",
                "--app-name=Мониторинг цен",
                "--icon=" + str(Path(__file__).parent / "assets/gnome-monitoring.svg"),
                "--",
                title,
                message,
            ],
            timeout=8,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Уведомление недоступно. {exc}", file=sys.stderr)


def scheduled(key):
    from gi.repository import GLib

    from gnome_jobs import collect

    config = Path(GLib.get_user_config_dir()) / "monitoring-prices/gnome.json"
    records = json.loads(config.read_text(encoding="utf-8"))
    for path, profile in records.items():
        if identity(path) == key and profile.get("daily"):
            break
    else:
        return
    name = profile["name"]
    summary = {}

    def event(e):
        kind = e["type"]
        if kind == "antibot" and e.get("active"):
            notify(name, "Требуется проверка в окне браузера.")
        elif kind in (
            "summary",
            "failure",
            "notice",
            "nothing",
            "changes",
            "stopped",
            "missing_links",
            "resumed",
        ):
            summary[kind] = e

    with tempfile.TemporaryDirectory() as folder:
        collect(path, profile, None, Path(folder) / "stop", event)
    if "summary" not in summary or "stopped" in summary:
        raise RuntimeError(
            summary.get("nothing", {}).get("message")
            or "Сбор не завершён. Проверьте магазины и ссылки."
        )
    message = f"Сбор завершён · ошибок: {summary['summary']['errors']}"
    if "resumed" in summary:
        message += f" · восстановлено: {summary['resumed']['count']}"
    if summary["summary"].get("network_errors"):
        message += f" · сетевых: {summary['summary']['network_errors']}. Проверьте подключение."
    if "missing_links" in summary:
        message += f" · без ссылок: {len(summary['missing_links']['items'])}"
    for kind in ("changes", "notice"):
        if kind in summary:
            message += "\n" + summary[kind]["message"]
    print(message)
    notify(name, message)


if __name__ == "__main__":
    try:
        scheduled(sys.argv[1])
    except (
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        subprocess.SubprocessError,
    ) as exc:
        notify("Не удалось собрать цены", str(exc))
        sys.exit(str(exc))
