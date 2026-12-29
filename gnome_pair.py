"""Two independent GNOME collection rows, owned by the active window."""
import tempfile
import threading
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk, Pango
from gnome_jobs import collect


def choose(monitor):
    w = monitor.w
    paths = [p for p in monitor.saved if p != w.path]
    if w.busy or w.edits or w.path not in monitor.saved or not paths:
        return
    dialog = Adw.AlertDialog(heading="Собрать две таблицы",
                             body="Первая таблица — " + monitor.saved[w.path]["name"])
    selector = Gtk.DropDown.new_from_strings([
        f'{monitor.saved[p]["name"]} · {Path(p).name}' for p in paths
    ])
    selector.set_tooltip_text("Второй мониторинг")
    dialog.set_extra_child(selector)
    dialog.add_response("cancel", "Отмена")
    dialog.add_response("start", "Запустить обе")
    dialog.set_response_appearance("start", Adw.ResponseAppearance.SUGGESTED)
    dialog.connect("response", lambda _, answer: start(monitor, paths[selector.get_selected()])
                   if answer == "start" else None)
    dialog.present(w)


def start(monitor, second):
    w = monitor.w
    if w.busy or w.edits or second == w.path:
        return
    paths = [w.path, second]
    profiles = [dict(monitor.saved[p]) for p in paths]
    a, b = profiles
    if Path(paths[0]).resolve() == Path(second).resolve():
        w.error("Выберите две разные книги.")
        return
    if (a["template"] == b["template"] == "all" and a["links"] and b["links"]
            and Path(a["links"]).resolve() == Path(b["links"]).resolve()):
        w.error("Для одновременного сбора выберите разные файлы ссылок.")
        return
    if (a["template"] == b["template"] and a["table"] == b["table"]
            and Path(a["root"]).resolve() == Path(b["root"]).resolve()
            and Path(paths[0]).name == Path(second).name):
        w.error("Совпадают имена отчётов. Выберите другую папку результатов.")
        return
    folder = tempfile.TemporaryDirectory()
    monitor.clear_pair()
    monitor.outputs.set_visible(False)
    monitor.stop = Path(folder.name) / "stop-0"
    w.busy = True
    w.open_button.set_sensitive(False)
    w.view.set_sensitive(False)
    monitor.update()
    monitor.start.set_label("Остановить обе")
    monitor.start.set_sensitive(True)
    monitor.progress.set_visible(True)
    monitor.progress.set_fraction(0)
    monitor.progress.set_show_text(False)
    monitor.message("Сбор двух таблиц…")
    monitor.pair_rows.set_visible(True)
    if any(p.get("awake") for p in profiles):
        monitor.inhibitor = w.get_application().inhibit(
            w, Gtk.ApplicationInhibitFlags.SUSPEND | Gtk.ApplicationInhibitFlags.IDLE, "Сбор цен"
        )
    jobs = []

    def complete():
        if not all(job.finished for job in jobs):
            return
        folder.cleanup()
        monitor.stop = None
        monitor.stop_pair = None
        if monitor.inhibitor:
            w.get_application().uninhibit(monitor.inhibitor)
            monitor.inhibitor = 0
        w.busy = False
        w.open_button.set_sensitive(True)
        w.view.set_sensitive(True)
        monitor.progress.set_visible(False)
        monitor.start.set_label("Собрать цены")
        monitor.update()
        title = "Сбор двух таблиц завершён"
        monitor.message(title)
        if not w.is_active() or any(job.changes for job in jobs):
            note = Gio.Notification.new(title)
            note.set_body("\n".join(job.changes or job.label.get_text() for job in jobs))
            w.get_application().send_notification("pair", note)

    def stop_all():
        for job in jobs:
            job.stop()

    monitor.stop_pair = stop_all
    for i, (path, profile) in enumerate(zip(paths, profiles)):
        jobs.append(Job(monitor, path, profile, Path(folder.name) / f"stop-{i}", jobs, complete))
    for job in jobs:
        threading.Thread(target=job.run, daemon=True).start()


class Job:
    def __init__(self, monitor, path, profile, flag, jobs, complete):
        self.monitor, self.path, self.profile = monitor, path, profile
        self.flag, self.jobs, self.complete = flag, jobs, complete
        self.digest = monitor.w.data["fingerprint"] if path == monitor.w.path else None
        self.finished = self.stopped = False
        self.summary = self.failure = self.changes = self.notice = ""
        self.done = self.total = 0
        self.row = Gtk.Box(spacing=6)
        self.label = Gtk.Label(hexpand=True, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.row.append(self.label)
        self.checks = Gtk.StringList()
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda _, item: item.set_child(Gtk.Label(xalign=0, wrap=True)))
        factory.connect("bind", lambda _, item: item.get_child().set_text(item.get_item().get_string()))
        view = Gtk.ListView(model=Gtk.NoSelection(model=self.checks), factory=factory)
        scroll = Gtk.ScrolledWindow(min_content_width=270, min_content_height=220, child=view)
        self.details = Gtk.MenuButton(label="Цены", popover=Gtk.Popover(child=scroll), sensitive=False)
        self.row.append(self.details)
        self.cancel = Gtk.Button(label="Остановить")
        self.cancel.connect("clicked", lambda *_: self.stop())
        self.row.append(self.cancel)
        monitor.pair_rows.append(self.row)
        self.status("Подготовка…")

    def status(self, message):
        text = f'{self.profile["name"]} · {message}'
        self.label.set_text(text)
        self.label.set_tooltip_text(text)

    def stop(self):
        if not self.finished:
            try:
                self.flag.touch()
            except OSError as error:
                self.monitor.w.error(str(error))
                return
            self.cancel.set_sensitive(False)
            self.status("Остановка и сохранение…")

    def run(self):
        error = ""
        try:
            collect(self.path, dict(self.profile, awake=False, parallel=True), self.digest, self.flag,
                    lambda event: GLib.idle_add(self.event, event))
        except Exception as exc:
            error = str(exc)
        GLib.idle_add(self.finish, error)

    def event(self, event):
        kind = event["type"]
        if kind in ("plan", "item"):
            self.done, self.total = event.get("done", 0), event["total"]
            total = sum(j.total for j in self.jobs)
            self.monitor.progress.set_fraction(min(1, sum(j.done for j in self.jobs) / max(1, total)))
            if kind == "item":
                price = event.get("price")
                value = f"{price} ₽" if price is not None else event.get("status", "")
                self.checks.append(f'{event.get("article", "")} · {event.get("store", "")} · {value}')
                self.details.set_sensitive(True)
            if self.cancel.get_sensitive():
                self.status(f'{self.done} из {self.total} · {event.get("store", "")} {event.get("article", "")}')
        elif kind == "antibot" and event["active"]:
            self.status("Проверьте Chrome · " + event["site"])
        elif kind == "stopped":
            self.stopped = True
        elif kind in ("nothing", "failure"):
            self.failure = event.get("detail") or event.get("message") or "Нет заданий"
        elif kind == "notice":
            self.notice = event["message"]
        elif kind == "changes":
            self.changes = self.profile["name"] + " · " + event["message"]
        elif kind == "summary":
            self.summary = f'Готово · ошибок: {event["errors"]}'
            self.file("Журнал", event["log"])
        elif kind in ("saved", "screenshot"):
            self.file("Excel" if kind == "saved" else "PNG", event["path"])

    def file(self, label, path):
        def open_file(*_):
            try:
                Gio.AppInfo.launch_default_for_uri(Path(path).as_uri(), None)
            except (GLib.Error, ValueError) as error:
                self.monitor.w.error(str(error))
        button = Gtk.Button(label=label)
        button.connect("clicked", open_file)
        self.row.append(button)

    def finish(self, error):
        self.finished = True
        self.cancel.set_visible(False)
        result = self.failure or error or ("Остановлено" if self.stopped else self.summary)
        self.status((result or "Нет итогового события") + (" · " + self.notice if self.notice else ""))
        self.complete()
