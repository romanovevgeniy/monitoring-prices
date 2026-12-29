"""WinUI weekly schedules. Each registration owns one or two independent workbooks."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid
from xml.etree import ElementTree as ET

from paths import DATA_DIR
from workbook_preview import preview

DIRECTORY = DATA_DIR / "schedules"
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
INTERVALS = (0, 30, 60, 120, 180, 240, 360, 480, 720)
NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
SYSTEM = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"


def key(value):
    if not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("Недопустимый идентификатор расписания.")
    return value


def times(plan):
    days, start, end, step = (plan[k] for k in ("days", "start", "end", "interval"))
    if not days or any(type(d) is not int or d not in range(7) for d in days):
        raise ValueError("Выберите хотя бы один день недели.")
    if any(type(v) is not int or not 0 <= v < 1440 for v in (start, end)) or step not in INTERVALS:
        raise ValueError("Проверьте время и интервал.")
    if not step:
        return [start]
    if start + step > end:
        raise ValueError("До конца периода должен помещаться хотя бы один повтор.")
    return list(range(start, end + 1, step))


def task_xml(plan, app, sid):
    root = ET.Element("Task", version="1.2", xmlns=NS)
    triggers = ET.SubElement(root, "Triggers")
    # Explicit local times keep the last run inside the chosen weekday.
    for minute in times(plan):
        trigger = ET.SubElement(triggers, "CalendarTrigger")
        ET.SubElement(trigger, "StartBoundary").text = f"2024-01-01T{minute//60:02}:{minute%60:02}:00"
        weekly = ET.SubElement(trigger, "ScheduleByWeek")
        selected = ET.SubElement(weekly, "DaysOfWeek")
        for day in sorted(set(plan["days"])):
            ET.SubElement(selected, DAYS[day])
        ET.SubElement(weekly, "WeeksInterval").text = "1"
    user = ET.SubElement(ET.SubElement(root, "Principals"), "Principal", id="Owner")
    ET.SubElement(user, "UserId").text = sid
    ET.SubElement(user, "LogonType").text = "InteractiveToken"
    ET.SubElement(user, "RunLevel").text = "LeastPrivilege"
    settings = ET.SubElement(root, "Settings")
    for name, value in (
        ("MultipleInstancesPolicy", "IgnoreNew"),
        ("DisallowStartIfOnBatteries", "false"), ("StopIfGoingOnBatteries", "false"),
        ("StartWhenAvailable", "false"), ("Enabled", str(plan["enabled"]).lower()),
        ("ExecutionTimeLimit", "PT0S"),
    ):
        ET.SubElement(settings, name).text = value
    action = ET.SubElement(ET.SubElement(root, "Actions", Context="Owner"), "Exec")
    ET.SubElement(action, "Command").text = str(app)
    ET.SubElement(action, "Arguments").text = "--scheduled " + key(plan["id"])
    return ET.tostring(root, encoding="utf-16", xml_declaration=True)


def system_tool(name, *args):
    result = subprocess.run([SYSTEM / name, *args], capture_output=True, timeout=30,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).decode("oem", errors="replace").strip()
                           or "Планировщик заданий Windows недоступен.")
    return result.stdout


def register(plan, remove=False):
    name = "MonitoringPrices-" + key(plan["id"])
    if remove:
        system_tool("schtasks.exe", "/Delete", "/TN", name, "/F")
        return
    sid = re.search(rb"S-1-[0-9-]+", system_tool("whoami.exe", "/user", "/fo", "csv", "/nh"))
    if not sid:
        raise RuntimeError("Не удалось определить пользователя Windows.")
    app = Path(sys.executable).parent.parent / "MonitoringPrices.exe"
    if not app.is_file():
        raise RuntimeError("Не найдено установленное приложение WinUI.")
    with tempfile.TemporaryDirectory() as folder:
        xml = Path(folder) / "schedule.xml"
        xml.write_bytes(task_xml(plan, app, sid.group().decode()))
        system_tool("schtasks.exe", "/Create", "/TN", name, "/XML", xml, "/F")


def check_book(job):
    if not Path(job["folder"]).is_dir():
        raise ValueError("Недоступна папка результатов.")
    if job["links"] and not Path(job["links"]).is_file():
        raise ValueError("Не найден файл ссылок.")
    data = preview(job["source"], job["template"])
    keys = {col["key"] for col in data["columns"]}
    if (data["template"] != job["template"] or data["table"] != job["table"]
            or not data["rows"] or not job["keys"] or not set(job["keys"]) <= keys):
        raise ValueError("Изменился формат книги. Настройте сбор заново.")


def validate(plan):
    times(plan)
    jobs = plan["jobs"]
    if len(jobs) not in (1, 2) or type(plan["enabled"]) is not bool:
        raise ValueError("Выберите одну или две таблицы.")
    used = set()
    for job in jobs:
        source = Path(job["source"]).resolve()
        name = source.stem + (" — samsungstore СПБ" if job["template"] == "tv-spb" else "")
        resources = [source, Path(job["folder"]).resolve() / job["table"] / (name + ".xlsx")]
        if job["links"]:
            resources.append(Path(job["links"]).resolve())
        for resource in resources:
            if resource in used:
                raise ValueError("Для книг нужны разные исходники, отчёты и файлы ссылок.")
            used.add(resource)
        if plan["enabled"]:
            check_book(job)


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(json.dumps(data, ensure_ascii=False).encode())
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def manage(action, plan):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    if action == "list":
        plans = []
        for path in sorted(DIRECTORY.glob("*.json")):
            item = read(path)
            key(item["id"])
            last = path.with_suffix(".last")
            item["last"] = read(last) if last.exists() else ""
            plans.append(item)
        return plans
    if action not in ("save", "delete"):
        raise ValueError("Неизвестная команда.")
    existing = bool(plan.get("id"))
    ident = key(plan["id"]) if existing else uuid.uuid4().hex
    path = DIRECTORY / (ident + ".json")
    old = read(path) if existing else None
    if action == "delete":
        if not old:
            raise ValueError("Расписание не найдено.")
        if not old.get("unregistered"):
            register(old, remove=True)
        path.unlink()
        path.with_suffix(".last").unlink(missing_ok=True)
        return {}
    plan["id"] = ident
    plan.pop("last", None)
    plan.pop("unregistered", None)
    validate(plan)
    register(plan)
    try:
        write(path, plan)
    except OSError:
        register(old or plan, remove=not old or bool(old.get("unregistered")))
        raise
    return plan


def collect(job):
    check_book(job)
    args = [sys.executable]
    if not getattr(sys, "frozen", False):
        args.append(str(Path(__file__).with_name("tools_main.py")))
    args.extend(["run", "--json", "--parallel", "--file", job["source"],
                 "--root", job["folder"], "--template", job["template"],
                 "--stores", ",".join(job["keys"]), "--history-db", str(DATA_DIR / "history.sqlite3")])
    if job["links"]:
        args.extend(["--links", job["links"]])
    result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-400:] or "Ошибка сборщика.")
    events = [json.loads(line[2:]) for line in result.stdout.splitlines() if line.startswith("@@")]
    summary = next((e for e in events if e["type"] == "summary"), None)
    report = next((e["path"] for e in events if e["type"] == "saved"), None)
    if not summary or not report:
        raise RuntimeError("Сбор завершился без отчёта. Проверьте магазины и ссылки.")
    return f'Ошибок: {summary["errors"]} · {report}'


def run(ident):
    path = DIRECTORY / (key(ident) + ".json")
    plan = read(path)
    if not plan["enabled"]:
        return
    last = path.with_suffix(".last")
    stamp = datetime.now().strftime("%d.%m.%Y %H:%M")
    write(last, stamp + " · Сбор запущен")
    jobs = plan["jobs"]
    failed = False
    messages = [stamp]
    if any(job.get("awake") for job in jobs) and os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(collect, job) for job in jobs]
        for job, future in zip(jobs, futures):
            try:
                message = future.result()
            except Exception as error:
                failed = True
                message = "Ошибка · " + str(error)
            messages.append(Path(job["source"]).name + " · " + message)
    if path.exists():
        write(last, "\n".join(messages))
    if failed:
        raise RuntimeError("\n".join(messages))


if __name__ == "__main__":
    try:
        action = sys.argv[1]
        if action == "run":
            run(sys.argv[2])
        elif action == "uninstall":
            for item in manage("list", {}):
                if not item.get("unregistered"):
                    register(item, remove=True)
                    item.pop("last", None)
                    write(DIRECTORY / (item["id"] + ".json"), dict(item, enabled=False, unregistered=True))
        else:
            print(json.dumps(manage(action, {} if action == "list" else json.load(sys.stdin))))
    except Exception as error:
        print(error, file=sys.stderr)
        sys.exit(1)
