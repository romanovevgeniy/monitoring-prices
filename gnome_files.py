"""Local file workflows for the GTK window."""

import json
from pathlib import Path
import shutil
import subprocess
import threading

from gi.repository import Adw, GLib, Gtk
from gnome_monitor import button
from gnome_jobs import BOOKS, worker


def request(action, **args):
    proc = subprocess.run(
        worker("books"),
        input=json.dumps(dict(action=action, args=args)),
        capture_output=True,
        encoding="utf-8",
    )
    if proc.returncode:
        raise ValueError(
            proc.stderr.strip().splitlines()[-1]
            if proc.stderr
            else "Не удалось обработать книгу."
        )
    return json.loads(proc.stdout)


def background(work, done):
    def run():
        try:
            value = work()
        except Exception as exc:
            GLib.idle_add(done, None, str(exc))
        else:
            GLib.idle_add(done, value, None)

    threading.Thread(target=run, daemon=True).start()


def save_new(window, name, create, success):
    chooser = Gtk.FileDialog(title="Создать новую книгу", initial_name=name)

    def picked(source, result):
        try:
            path = source.save_finish(result).get_path()
        except GLib.Error as exc:
            if not exc.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                window.error(str(exc))
            return
        if not path or not path.lower().endswith(".xlsx") or Path(path).exists():
            window.error(
                "Выберите новое имя локального файла с расширением .xlsx. Существующие книги не заменяются."
            )
            return
        wait = Adw.Dialog(
            title="Создание книги",
            can_close=False,
            child=Adw.StatusPage(
                title="Создаём книгу…", child=Gtk.Spinner(spinning=True)
            ),
        )
        wait.present(window)

        def done(_, error):
            wait.force_close()
            if error:
                window.error(error)
            else:
                success(path)

        background(lambda: create(path), done)

    chooser.save(window, None, picked)


def copy_template(source, path):
    with open(source, "rb") as src, open(path, "xb") as target:
        shutil.copyfileobj(src, target)


def templates(window):
    dialog = Adw.PreferencesDialog(title="Создать рабочую копию")
    page = Adw.PreferencesPage()
    dialog.add(page)
    group = Adw.PreferencesGroup(
        title="Комплектные таблицы",
        description="Выберите шаблон и сохраните копию под новым именем.",
    )
    page.add(group)

    def select(_, src):
        dialog.close()
        save_new(window, src.name, lambda path: copy_template(src, path), window.load)

    for src in sorted(BOOKS.glob("*.xlsx")):
        title = (
            "Смартфоны и планшеты"
            if "смартфоны" in src.name or "Smartphones" in src.name
            else "ТВ · samsungstore СПБ"
            if "СПБ" in src.name or "SPB" in src.name
            else "ТВ · Все магазины"
        )
        row = Adw.ActionRow(
            title=title, subtitle=src.name, activatable=True, use_markup=False
        )
        row.connect("activated", select, src)
        group.add(row)
    dialog.present(window)


class LinksDialog(Adw.Dialog):
    def __init__(self, window, profile):
        super().__init__(
            title="Ссылки магазинов", content_width=680, content_height=470
        )
        self.window = window
        self.args = dict(path=profile["links"], sheet=profile["table"])
        self.edits = {}
        self.connect("close-attempt", self.confirm)
        layout = Adw.ToolbarView()
        self.set_child(layout)
        header = Adw.HeaderBar()
        layout.add_top_bar(header)
        self.save_button = button("Сохранить", self.save)
        self.save_button.add_css_class("suggested-action")
        self.save_button.set_sensitive(False)
        header.pack_end(self.save_button)
        self.page = Adw.PreferencesPage()
        layout.set_content(self.page)
        group = Adw.PreferencesGroup(
            title=Path(profile["links"]).name,
            description="Выберите артикул и магазин. Введите URL, «-» для отсутствующего товара или оставьте поле пустым.",
        )
        self.page.add(group)
        self.article = Adw.ComboRow(title="Артикул", enable_search=True)
        self.store = Adw.ComboRow(title="Магазин")
        self.entry = Adw.EntryRow(title="Ссылка на товар")
        for item in (self.article, self.store, self.entry):
            group.add(item)
        self.article.connect("notify::selected", self.select_article)
        self.store.connect("notify::selected", self.select_store)
        self.entry.connect("changed", self.changed)
        self.current = None
        self.data = None
        self.present(window)
        self.load()

    def load(self, changes=None):
        self.pending = True
        self.page.set_sensitive(False)
        self.save_button.set_sensitive(False)
        self.set_can_close(False)
        background(lambda: request("links", **self.args, changes=changes), self.loaded)

    def loaded(self, data, error):
        self.pending = False
        self.set_can_close(not self.edits)
        if error:
            if self.data:
                self.page.set_sensitive(True)
                self.save_button.set_sensitive(True)
            else:
                self.force_close()
            self.window.error(error)
            return
        if self.data:
            self.edits.clear()
            self.force_close()
            self.window.overlay.add_toast(Adw.Toast(title="Ссылки сохранены"))
            return
        self.data = data
        self.by_row = {}
        for entry in data["rows"]:
            self.by_row.setdefault(entry[0], []).append(entry)
        self.groups = list(self.by_row.values())
        self.article.set_model(Gtk.StringList.new([g[0][2] for g in self.groups]))
        self.select_article()
        self.page.set_sensitive(True)

    def select_article(self, *_):
        i = self.article.get_selected()
        if i >= len(self.groups):
            return
        self.cells = self.groups[i]
        self.store.set_model(Gtk.StringList.new([cell[3] for cell in self.cells]))
        self.select_store()

    def select_store(self, *_):
        i = self.store.get_selected()
        if i >= len(self.cells):
            return
        self.current = None
        row, col, _, _, value = self.cells[i]
        self.entry.set_text(self.edits.get((row, col), value))
        self.current = (row, col, value)

    def changed(self, *_):
        if not self.current:
            return
        row, col, old = self.current
        value = self.entry.get_text()
        if value == old:
            self.edits.pop((row, col), None)
        else:
            self.edits[row, col] = value
        self.save_button.set_sensitive(bool(self.edits))
        self.set_can_close(not self.edits)

    def save(self):
        self.load(
            dict(
                fingerprint=self.data["fingerprint"],
                edits=[[r, c, v] for (r, c), v in self.edits.items()],
            )
        )

    def confirm(self, *_):
        if self.pending:
            return
        dialog = Adw.AlertDialog(heading="Отменить изменения ссылок?")
        dialog.add_response("cancel", "Вернуться")
        dialog.add_response("discard", "Отменить правки")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect(
            "response", lambda _, r: self.force_close() if r == "discard" else None
        )
        dialog.present(self.window)
