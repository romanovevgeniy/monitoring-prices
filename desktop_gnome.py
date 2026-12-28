"""GNOME workbook workspace. Run with the system Python."""

import json
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango

import gnome_desktop
from gnome_monitor import Monitor
from gnome_jobs import worker

FILTERS = ("Все товары", "Конкурент дешевле", "Ошибки", "Неподтверждённые цены")


def workbook(path, changes=None, profile=None):
    cmd = [
        *worker("preview"),
        "--file",
        str(path),
    ]
    if profile:
        cmd.extend(["--template", profile["template"]])
        if profile["template"] == "all":
            cmd.extend(["--stores", ",".join(profile["stores"])])
    if changes:
        cmd.extend(["--changes", json.dumps(changes)])
    result = subprocess.run(cmd, capture_output=True, encoding="utf-8")
    if result.returncode:
        if result.stdout:
            raise ValueError(json.loads(result.stdout)["error"])
        raise RuntimeError(
            result.stderr.strip() or "Не удалось запустить предпросмотр."
        )
    return json.loads(result.stdout)


def matches(row, query, mode, store=None):
    if query not in row["article"].casefold():
        return False
    if store is not None:
        code = row["statuses"][store]["code"]
        return (
            True,
            row["lower"][store],
            code == "error",
            code not in ("fresh", "unavailable"),
        )[mode]
    codes = {s["code"] for s in row["statuses"]}
    return (
        True,
        row["cheaper"],
        "error" in codes,
        bool(codes - {"fresh", "unavailable"}),
    )[mode]


class Product(GObject.Object):
    def __init__(self, row):
        super().__init__()
        self.row = row


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(
            application=app,
            title="Мониторинг цен",
            default_width=1030,
            default_height=700,
        )
        Gtk.IconTheme.get_for_display(self.get_display()).add_search_path(
            str(gnome_desktop.ICONS)
        )
        self.set_icon_name("gnome-monitoring")
        self.edits = {}
        self.busy = False
        self.path = None
        self.connect("close-request", self.close_requested)
        self.overlay = Adw.ToastOverlay()
        self.set_content(self.overlay)
        layout = Adw.ToolbarView()

        header = Adw.HeaderBar()
        layout.add_top_bar(header)
        self.heading = Adw.WindowTitle(title="Мониторинг цен")
        header.set_title_widget(self.heading)
        self.open_button = Gtk.Button(
            label="Открыть…", tooltip_text="Открыть таблицу (Ctrl+O)"
        )
        self.open_button.connect("clicked", lambda *_: self.choose())
        header.pack_start(self.open_button)
        self.save_button = Gtk.Button(
            label="Сохранить",
            sensitive=False,
            tooltip_text="Сохранить цены НОСИМО (Ctrl+S)",
        )
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", lambda *_: self.save())
        self.save_button.set_visible(False)
        header.pack_end(self.save_button)
        self.stack = Gtk.Stack()
        layout.set_content(self.stack)
        start = Gtk.Button(label="Выбрать таблицу…", halign=Gtk.Align.CENTER)
        start.add_css_class("suggested-action")
        start.add_css_class("pill")
        start.connect("clicked", lambda *_: self.choose())
        self.stack.add_named(
            Adw.StatusPage(
                title="Мониторинг цен",
                icon_name="gnome-monitoring",
                description="Откройте таблицу Excel или перетащите её сюда, чтобы сравнить цены магазинов с НОСИМО.",
            ),
            "start",
        )
        self.stack.add_named(
            Gtk.Spinner(
                spinning=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER
            ),
            "busy",
        )
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.stack.add_named(page, "table")
        bar = Gtk.Box(
            spacing=10, margin_top=10, margin_bottom=10, margin_start=12, margin_end=12
        )
        self.monitor = Monitor(self, layout, header, page)
        copies = Gtk.Button(label="Создать из шаблона…", halign=Gtk.Align.CENTER)
        copies.connect("clicked", lambda *_: self.monitor.templates())
        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        initial = self.stack.get_child_by_name("start")
        browse = Gtk.Button(
            label="Мои мониторинги",
            halign=Gtk.Align.CENTER,
            css_classes=["pill", "suggested-action"],
        )
        split = self.monitor.split
        browse.connect("clicked", lambda *_: split.set_show_sidebar(True))
        buttons.append(browse)

        default_intro = initial.get_description()

        def update_start(*_):
            hidden = bool(self.monitor.saved) and not split.get_show_sidebar()
            browse.set_visible(hidden)
            if hidden:
                start.remove_css_class("suggested-action")
            else:
                start.add_css_class("suggested-action")
            if self.monitor.saved:
                initial.set_description(
                    "Выберите сохранённый мониторинг или откройте другую таблицу Excel."
                )

            else:
                initial.set_description(default_intro)

        split.connect("notify::sidebar", update_start)
        split.connect("notify::show-sidebar", update_start)
        update_start()
        buttons.append(start)
        buttons.append(copies)
        initial.set_child(buttons)
        page.append(bar)
        self.search = Gtk.SearchEntry(
            placeholder_text="Поиск по артикулу", hexpand=True
        )
        self.search.connect("search-changed", self.refresh)
        bar.append(self.search)
        self.mode = Gtk.DropDown.new_from_strings(FILTERS)
        self.mode.connect("notify::selected", self.refresh)
        bar.append(self.mode)
        self.compact = False
        self.store = Gtk.DropDown(visible=False, tooltip_text="Магазин для сравнения")
        self.store.update_property([Gtk.AccessibleProperty.LABEL], ["Магазин"])
        self.store.connect("notify::selected", lambda *_: self.sync_columns())
        bar.append(self.store)
        self.products = Gio.ListStore.new(Product)
        self.filtered = Gtk.FilterListModel(model=self.products)
        self.view = Gtk.ColumnView(
            model=Gtk.NoSelection(model=self.filtered), show_row_separators=True
        )
        self.empty = Adw.StatusPage(
            title="Нет совпадений",
            icon_name="edit-find-symbolic",
            description="Измените запрос или фильтр.",
        )
        self.results = Gtk.Stack(vexpand=True)
        self.results.add_named(Gtk.ScrolledWindow(child=self.view), "rows")
        self.results.add_named(self.empty, "empty")
        page.append(self.results)
        self.footer = Gtk.Label(
            margin_top=8, margin_bottom=8, wrap=True, justify=Gtk.Justification.CENTER
        )
        self.footer.add_css_class("caption")
        page.append(self.footer)
        gnome_desktop.setup(self, app)
        compact = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 620sp"))
        compact.add_setter(self.monitor.split, "collapsed", True)
        compact.add_setter(bar, "orientation", Gtk.Orientation.VERTICAL)
        compact.add_setter(
            self.monitor.controls, "orientation", Gtk.Orientation.VERTICAL
        )
        compact.add_setter(self.monitor.outputs, "spacing", 3)
        for widget, icon in [
            (self.open_button, "document-open-symbolic"),
            (self.save_button, "document-save-symbolic"),
            (self.monitor.history, "document-open-recent-symbolic"),
        ]:
            label = widget.get_label()
            widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
            compact.connect("apply", lambda _, b=widget, i=icon: b.set_icon_name(i))
            compact.connect(
                "unapply", lambda _, b=widget, text=label: b.set_label(text)
            )
        compact.connect("apply", lambda _: self.set_compact(True))
        compact.connect("unapply", lambda _: self.set_compact(False))
        self.add_breakpoint(compact)

    def set_compact(self, compact):
        self.compact = compact
        self.sync_columns()

    def sync_columns(self):
        columns = self.view.get_columns()
        if columns.get_n_items() < 2:
            return
        while columns.get_n_items() > 2:
            self.view.remove_column(columns.get_item(2))
        stores = self.data["columns"]
        self.store.set_visible(self.compact and len(stores) > 1)
        if self.store.get_visible():
            self.column("Цена", self.store.get_selected())
        else:
            for i, store in enumerate(stores):
                self.column(store["name"], i)
        self.refresh()

    def close_requested(self, *_):
        if self.busy:
            if self.monitor.stop:
                self.overlay.add_toast(
                    Adw.Toast(title="Перед закрытием остановите сбор цен")
                )
            return True
        if self.edits:
            self.confirm(self.close)
            return True
        return False

    def confirm(self, action):
        dialog = Adw.AlertDialog(
            heading="Отменить изменения?",
            body="Несохранённые цены НОСИМО будут потеряны.",
        )
        dialog.add_response("cancel", "Вернуться")
        dialog.add_response("discard", "Отменить правки")
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")

        def respond(_, response):
            if response == "discard":
                self.edits.clear()
                if self.path:
                    self.display(self.data)
                action()

        dialog.connect("response", respond)
        dialog.present(self)

    def choose(self):
        if self.busy:
            return
        files = Gtk.FileFilter(name="Таблицы Excel")
        files.add_suffix("xlsx")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(files)
        dialog = Gtk.FileDialog(title="Открыть таблицу", filters=filters)

        def selected(source, result):
            try:
                path = source.open_finish(result).get_path()
            except GLib.Error as error:
                if not error.matches(
                    Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED
                ):
                    self.error(str(error))
                return
            gnome_desktop.open_files(
                self, [Gio.File.new_for_path(path)] if path else []
            )

        dialog.open(self, None, selected)

    def save(self):
        if self.busy or not self.edits:
            return
        self.load(
            self.path,
            {
                "fingerprint": self.data["fingerprint"],
                "edits": [{"row": k, "value": v} for k, v in self.edits.items()],
            },
        )

    def error(self, message):
        dialog = Adw.AlertDialog(
            heading="Не удалось выполнить операцию", body=message, body_use_markup=False
        )
        dialog.add_response("ok", "Закрыть")
        dialog.present(self)

    def load(self, path, changes=None, profile=None, completion=None):
        if self.busy:
            return
        path = str(path)
        selected = profile or self.monitor.saved.get(path)
        records = {**self.monitor.saved, path: profile} if profile else None
        self.monitor.actions.set_sensitive(False)
        self.monitor.list.set_sensitive(False)
        self.busy = True
        self.open_button.set_sensitive(False)
        self.save_button.set_sensitive(False)
        self.stack.set_visible_child_name("busy")

        def finish(data, error, source=None):
            self.busy = False
            self.open_button.set_sensitive(True)
            self.monitor.list.set_sensitive(True)
            self.monitor.actions.set_sensitive(True)
            if error:
                self.save_button.set_sensitive(bool(self.edits))
                self.stack.set_visible_child_name("table" if self.path else "start")
                self.error(error)
                return
            if records:
                self.monitor.apply_profiles(records)
            self.source = source
            self.path = path
            self.edits.clear()
            if not changes and not completion:
                self.search.set_text("")
                self.mode.set_selected(0)
            self.display(data)
            self.monitor.loaded()
            if completion:
                self.monitor.message(completion)
                self.overlay.add_toast(Adw.Toast(title=completion))
            if changes:
                self.overlay.add_toast(Adw.Toast(title="Цены сохранены"))

        def run():
            try:
                source = workbook(path, changes)
                data = source
                if selected:
                    available = {c["key"] for c in source["columns"]}
                    if selected["table"] != source["table"] or (
                        selected["template"] == "all"
                        and (
                            source["template"] != "all"
                            or not selected["stores"]
                            or not set(selected["stores"]) <= available
                        )
                    ):
                        raise ValueError(
                            "Формат книги изменился. Уберите мониторинг из списка и откройте книгу заново."
                        )
                    data = workbook(path, profile=selected)
                if records:
                    self.monitor.persist(records)
            except Exception as exc:
                GLib.idle_add(finish, None, str(exc))
            else:
                GLib.idle_add(finish, data, None, source)

        threading.Thread(target=run, daemon=True).start()

    def display(self, data):
        previous = self.store.get_selected_item()
        name = previous.get_string() if previous else None
        self.data = data
        profile = self.monitor.saved.get(self.path)
        self.heading.set_title(profile["name"] if profile else data["filename"])
        self.heading.set_tooltip_text(self.path)
        self.heading.set_subtitle("Исходная таблица · " + data["table"])
        columns = self.view.get_columns()
        while columns.get_n_items():
            self.view.remove_column(columns.get_item(0))
        names = [col["name"] for col in data["columns"]]
        self.store.set_model(Gtk.StringList.new(names))
        if name in names:
            self.store.set_selected(names.index(name))
        self.filtered.set_filter(None)
        self.products.splice(
            0, self.products.get_n_items(), [Product(r) for r in data["rows"]]
        )
        self.column("Артикул", -2)
        self.column("НОСИМО", -1)
        self.sync_columns()
        self.stack.set_visible_child_name("table")

    def refresh(self, *_):
        query = self.search.get_text().strip().casefold()
        mode = self.mode.get_selected()
        store = self.store.get_selected() if self.store.get_visible() else None
        self.filtered.set_filter(
            Gtk.CustomFilter.new(lambda p: matches(p.row, query, mode, store))
        )
        self.results.set_visible_child_name(
            "rows" if self.filtered.get_n_items() else "empty"
        )
        self.update_footer()

    def update_footer(self):
        text = (
            f"Показано {self.filtered.get_n_items()} из {self.products.get_n_items()}"
        )
        if self.edits:
            text += f"   ·   Несохранённых цен: {len(self.edits)}   ·   Сравнение обновится после сохранения"
        self.footer.set_text(text)
        self.monitor.update()
        self.save_button.set_visible(bool(self.edits))
        self.save_button.set_sensitive(bool(self.edits) and not self.busy)

    def show_report(self, path):
        from gnome_files import background

        from gnome_monitor import button

        profile = self.monitor.saved.get(self.path)
        if not profile or self.busy:
            return
        dialog = Adw.Dialog(title="Отчёт", content_width=960, content_height=620)
        layout = Adw.ToolbarView()
        dialog.set_child(layout)
        header = Adw.HeaderBar()
        layout.add_top_bar(header)
        layout.set_content(
            Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        )
        dialog.present(self)

        def loaded(data, error):
            if error:
                dialog.close()
                self.error(error)
                return
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            layout.set_content(page)
            summary = data["summary"]
            page.append(
                Gtk.Label(
                    label=f"Товаров: {summary['total']}   ·   Конкурент дешевле: {summary['cheaper']}   ·   Ошибки: {summary['errors']}",
                    wrap=True,
                )
            )
            filters = Gtk.DropDown.new_from_strings(FILTERS)
            search = Gtk.SearchEntry(placeholder_text="Поиск по артикулу", hexpand=True)
            bar = Gtk.Box(spacing=8, margin_start=12, margin_end=12)
            bar.append(search)
            bar.append(filters)
            page.append(bar)
            products = Gio.ListStore.new(Product)

            def filter_rows(*_):
                query = search.get_text().strip().casefold()
                products.splice(
                    0,
                    products.get_n_items(),
                    [
                        Product(r)
                        for r in data["rows"]
                        if matches(r, query, filters.get_selected())
                    ],
                )

            search.connect("search-changed", filter_rows)
            filters.connect("notify::selected", filter_rows)
            filter_rows()
            view = Gtk.ColumnView(
                model=Gtk.NoSelection(model=products), show_row_separators=True
            )
            self.column("Артикул", -2, view)
            self.column("НОСИМО", -1, view)
            for i, col in enumerate(data["columns"]):
                self.column(col["name"], i, view)
            page.append(Gtk.ScrolledWindow(child=view, vexpand=True))
            if data["retryPairs"]:

                def retry():
                    dialog.close()
                    self.monitor.launch(retry=path)

                again = button("Повторить ошибки", retry)
                again.set_sensitive(not self.edits)
                again.set_tooltip_text(
                    "Сохраните правки перед повтором"
                    if self.edits
                    else "Проверить только ошибочные пары товар–магазин"
                )
                header.pack_end(again)

        background(lambda: workbook(path, profile=profile), loaded)

    def column(self, title, index, report_view=None):
        factory = Gtk.SignalListItemFactory()

        def setup(_, item):
            if index == -1 and report_view is None:
                entry = Gtk.Entry(
                    xalign=1,
                    width_chars=8,
                    max_width_chars=10,
                    has_frame=True,
                    valign=Gtk.Align.CENTER,
                )
                entry.connect("changed", changed)
                item.set_child(entry)
            elif index == -2:
                link = Gtk.Button(
                    halign=Gtk.Align.START,
                    valign=Gtk.Align.CENTER,
                    css_classes=["flat", "link"],
                    tooltip_text="Динамика цены товара",
                )

                def show_product(*_):
                    from gnome_product import show

                    row = item.get_item().row
                    store = None
                    if report_view is None and self.store.get_visible():
                        store = self.data["columns"][self.store.get_selected()]["key"]
                    show(self, self.path, self.data, row["article"], row["base"], store)

                link.connect("clicked", show_product)
                item.set_child(link)
            elif index == -1:
                item.set_child(Gtk.Label(xalign=1, selectable=True))
            else:
                box = Gtk.Box(
                    orientation=Gtk.Orientation.VERTICAL, margin_top=6, margin_bottom=6
                )
                box.append(Gtk.Label(xalign=1, css_classes=["numeric"]))
                status = Gtk.Label(xalign=1)
                status.add_css_class("caption")
                box.append(status)
                item.set_child(box)

        def changed(entry):
            row = entry.source
            if row is None:
                return
            if entry.get_text() == row["base"]:
                self.edits.pop(row["row"], None)
            else:
                self.edits[row["row"]] = entry.get_text()
            self.update_footer()

        def bind(_, item):
            row = item.get_item().row
            child = item.get_child()
            if index == -2:
                child.set_label(row["article"])
                label = child.get_child()
                attrs = Pango.AttrList()
                attrs.insert(Pango.attr_insert_hyphens_new(False))
                label.set_attributes(attrs)
                label.set_wrap(True)
                label.set_wrap_mode(Pango.WrapMode.CHAR)
                label.set_xalign(0)
                label.set_max_width_chars(22)
                child.set_tooltip_text("Динамика цены · " + row["article"])
            elif index == -1 and report_view is not None:
                child.set_text(row["baseDisplay"])
            elif index == -1:
                child.source = None
                child.set_text(self.edits.get(row["row"], row["base"]))
                title = "Цена НОСИМО · " + row["article"]
                child.set_tooltip_text(title)
                child.update_property([Gtk.AccessibleProperty.LABEL], [title])
                child.source = row
            else:
                status = row["statuses"][index]
                price = child.get_first_child()
                price.set_text(
                    ("↓ " if row["lower"][index] else "") + row["prices"][index]
                )
                price.set_css_classes(
                    ["numeric", "error"] if row["lower"][index] else ["numeric"]
                )
                label = child.get_last_child()
                label.set_text(status["label"])
                label.set_css_classes(
                    ["caption", "warning" if status["code"] == "error" else "dim-label"]
                )
                child.set_tooltip_text(status["message"] or None)

        factory.connect("setup", setup)
        factory.connect("bind", bind)
        (report_view if report_view is not None else self.view).append_column(
            Gtk.ColumnViewColumn(
                title=title, factory=factory, expand=True, resizable=True
            )
        )


if __name__ == "__main__":
    sys.exit(gnome_desktop.application(Window).run(sys.argv))
