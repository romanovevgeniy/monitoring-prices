"""Saved GNOME monitors and the run.py event stream."""

import hashlib
import sqlite3
import json
from pathlib import Path
import tempfile
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk, Pango, GObject
from gnome_history import HistoryDialog
from monitoring_templates import TV_SPB, TEMPLATES

from gnome_jobs import collect, stream, worker
from gnome_schedule import save_profiles, TIME


def button(label, callback):
    widget = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
    widget.connect("clicked", lambda *_: callback())
    return widget


def box(vertical=False):
    return Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL
        if vertical
        else Gtk.Orientation.HORIZONTAL,
        spacing=8,
        margin_start=12,
        margin_end=12,
        margin_top=6,
        margin_bottom=6,
    )


class Monitor:
    def __init__(self, window, layout, header, page):
        self.w = window
        self.file = Path(GLib.get_user_config_dir()) / "monitoring-prices/gnome.json"
        self.saved = {}
        try:
            records = json.loads(self.file.read_text())
            for path, p in records.items():
                if (
                    isinstance(p, dict)
                    and all(
                        isinstance(p.get(k), str)
                        for k in ("name", "root", "links", "template", "table")
                    )
                    and p["template"] in TEMPLATES
                    and (
                        p.get("daily") is None
                        or isinstance(p.get("daily"), str)
                        and TIME.fullmatch(p["daily"])
                    )
                    and type(p.get("alert", 0)) is int
                    and 0 <= p.get("alert", 0) <= 100
                    and isinstance(p.get("stores"), list)
                    and all(isinstance(s, str) for s in p["stores"])
                ):
                    self.saved[path] = p
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError):
            self.file = None
        self.split = Adw.OverlaySplitView(
            content=layout, min_sidebar_width=210, max_sidebar_width=260
        )
        window.overlay.set_child(self.split)
        window.set_size_request(420, 360)
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 900sp"))
        bp.add_setter(self.split, "collapsed", True)
        window.add_breakpoint(bp)
        toggle = Gtk.ToggleButton(
            icon_name="adw-sidebar-symbolic", tooltip_text="Мониторинги (F9)"
        )
        self.split.bind_property(
            "show-sidebar",
            toggle,
            "active",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        header.pack_start(toggle)
        sidebar = Adw.ToolbarView()
        sidebar.add_top_bar(
            Adw.HeaderBar(title_widget=Adw.WindowTitle(title="Мониторинги"))
        )
        self.find = Gtk.SearchEntry(
            placeholder_text="Поиск мониторинга",
            margin_start=8,
            margin_end=8,
            margin_bottom=6,
        )
        self.find.connect("search-changed", self.filter_profiles)
        sidebar.add_top_bar(self.find)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.no_matches = Gtk.Label(
            label="Нет совпадений", css_classes=["dim-label"], margin_top=16
        )
        self.list.add_css_class("navigation-sidebar")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self.no_matches)
        content.append(self.list)
        sidebar.set_content(
            Gtk.ScrolledWindow(child=content, hscrollbar_policy=Gtk.PolicyType.NEVER)
        )
        self.sidebar = sidebar
        self.toggle = toggle
        self.rebuild()
        self.controls = box()
        page.append(self.controls)
        self.status = Gtk.Label(
            xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END
        )
        self.controls.append(self.status)
        self.actions = Gtk.MenuButton(
            icon_name="view-more-symbolic", tooltip_text="Действия с таблицей"
        )
        pop = Gtk.Popover()
        self.actions.set_popover(pop)
        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        pop.set_child(menu)

        def action(label, fn):
            item = button(label, lambda: (pop.popdown(), fn()))
            item.add_css_class("flat")
            menu.append(item)
            return item

        self.nosimo = action("Обновить НОСИМО…", self.confirm_nosimo)
        self.edit = action("Редактировать ссылки…", self.edit_links)
        self.fill = action("Подобрать ссылки…", self.confirm_fill)
        self.copies = action("Создать из шаблона…", self.templates)
        import gnome_desktop

        menu.append(Gtk.Separator())
        self.backups = action("Резервные копии истории…", self.show_backups)
        action("Сочетания клавиш", lambda: gnome_desktop.shortcuts(self.w))
        action("О приложении", lambda: gnome_desktop.about(self.w))
        self.actions.set_tooltip_text("Главное меню")
        self.actions.set_primary(True)
        self.inhibitor = 0
        header.pack_end(self.actions)

        self.history = button("История", self.show_history)
        buttons = Gtk.Box(spacing=6, halign=Gtk.Align.END)
        self.controls.append(buttons)
        self.history.set_tooltip_text("История цен (Ctrl+H)")
        buttons.append(self.history)
        self.settings = button("Настроить", self.configure)
        self.settings.set_tooltip_text("Настроить мониторинг (Ctrl+,)")
        buttons.append(self.settings)
        self.start = button("Собрать цены", self.launch)
        self.start.add_css_class("suggested-action")
        buttons.append(self.start)
        import gnome_pair

        self.stop_pair = None
        self.pair = button("Собрать две таблицы…", lambda: gnome_pair.choose(self))
        page.append(self.pair)
        self.pair_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, visible=False)
        page.append(self.pair_rows)
        self.progress = Gtk.ProgressBar(visible=False)
        page.append(self.progress)
        self.outputs = box()
        self.outputs.set_visible(False)
        page.append(self.outputs)
        self.stop = None
        self.update()
        if not self.saved:
            self.split.set_show_sidebar(False)
        self.split.connect(
            "notify::collapsed",
            lambda view, _: view.set_show_sidebar(
                bool(self.saved) and not view.get_collapsed()
            ),
        )

    def persist(self, records):
        if self.file is None:
            raise ValueError(
                "Не удалось прочитать gnome.json. Проверьте настройки мониторингов."
            )
        save_profiles(self.file, self.saved, records)

    def apply_profiles(self, records):
        if records and not self.saved and not self.split.get_collapsed():
            self.split.set_show_sidebar(True)
        self.saved = records
        self.rebuild()
        return True

    def rebuild(self):
        while self.list.get_first_child():
            self.list.remove(self.list.get_first_child())
        self.toggle.set_visible(bool(self.saved))
        if not self.saved:
            self.split.set_show_sidebar(False)
        self.split.set_sidebar(self.sidebar if self.saved else None)
        self.rows = {}
        self.find.set_visible(len(self.saved) >= 4)
        if not self.find.get_visible():
            self.find.set_text("")
        for path, p in self.saved.items():
            row = Adw.ActionRow(
                title=p["name"],
                subtitle=p["table"]
                + (f" · ежедневно {p['daily']}" if p.get("daily") else ""),
                title_lines=2,
                use_markup=False,
                activatable=True,
                tooltip_text=path,
            )
            row.current = Gtk.Image(
                icon_name="object-select-symbolic", css_classes=["accent"]
            )
            row.add_prefix(row.current)
            self.rows[path] = row
            row.connect("activated", lambda _, file=path: self.open_profile(file))
            remove = Gtk.Button(
                icon_name="list-remove-symbolic",
                tooltip_text="Убрать из списка без удаления файла",
                valign=Gtk.Align.CENTER,
                css_classes=["flat"],
            )
            remove.connect("clicked", lambda _, file=path: self.confirm_forget(file))
            row.add_suffix(remove)
            self.list.append(row)
        self.filter_profiles()
        self.mark_current()

    def filter_profiles(self, *_):
        query = self.find.get_text().strip().casefold()
        for path, row in self.rows.items():
            text = " ".join((row.get_title(), row.get_subtitle(), Path(path).name))
            row.set_visible(query in text.casefold())
        self.no_matches.set_visible(
            not any(r.get_visible() for r in self.rows.values())
        )

    def mark_current(self):
        for path, row in self.rows.items():
            current = path == self.w.path
            row.current.set_visible(current)
            row.update_state([Gtk.AccessibleState.SELECTED], [int(current)])

    def open_profile(self, path):
        if self.w.busy:
            return
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)
        if path == self.w.path:
            return
        if not Path(path).is_file():
            self.w.error(
                f"Книга не найдена. Проверьте путь или откройте её из новой папки.\n{path}"
            )
            return
        self.open(path)

    def confirm_forget(self, path):
        if self.w.busy:
            return
        profile = self.saved[path]
        message = "Настройки мониторинга будут удалены. Книга, результаты и история цен сохранятся."
        if profile.get("daily"):
            message += f" Ежедневный сбор в {profile['daily']} прекратится."
        dialog = Adw.AlertDialog(
            heading=f"Убрать «{profile['name']}» из списка?",
            heading_use_markup=False,
            body=message,
        )
        dialog.add_response("cancel", "Отмена")
        dialog.add_response("remove", "Убрать")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect(
            "response",
            lambda _, choice: self.forget(path) if choice == "remove" else None,
        )
        dialog.present(self.w)

    def forget(self, path):
        from gnome_files import background

        if self.w.busy:
            return
        records = {k: v for k, v in self.saved.items() if k != path}
        self.w.busy = True
        self.w.get_content().set_sensitive(False)

        def done(_, error):
            self.w.busy = False
            self.w.get_content().set_sensitive(True)
            if error:
                self.w.error(error)
                return
            self.apply_profiles(records)
            self.update()
            if path == self.w.path:
                self.outputs.set_visible(False)
                self.w.heading.set_title(Path(path).name)

        background(lambda: self.persist(records), done)

    def open(self, path):
        if self.w.busy:
            return
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)
        if self.w.edits:
            self.w.confirm(lambda: self.w.load(path))
        else:
            self.w.load(path)

    def show_backups(self):
        from gnome_recovery import show_backups

        show_backups(self.w)

    def show_history(self):
        try:
            HistoryDialog(self.w.path, self.w.data).present(self.w)
        except (sqlite3.Error, ValueError, OSError) as exc:
            self.w.error(f"Не удалось открыть историю. {exc}")

    def update(self):
        self.history.set_sensitive(not self.w.busy)
        self.backups.set_sensitive(not self.w.busy)
        w = self.w
        profile = self.saved.get(w.path)
        for item in (self.edit, self.fill):
            item.set_visible(bool(profile and profile["template"] == "all"))
        self.nosimo.set_visible(bool(w.path))
        for item in (self.nosimo, self.edit, self.fill, self.copies):
            item.set_sensitive(not w.busy and not w.edits)
        self.settings.set_sensitive(not w.busy and not w.edits)
        self.start.set_visible(bool(profile) or bool(self.stop))
        if profile:
            self.settings.remove_css_class("suggested-action")
        else:
            self.settings.add_css_class("suggested-action")
        self.start.set_sensitive(bool(self.stop_pair) or (not w.busy and not w.edits and bool(profile)))
        self.pair.set_visible(bool(profile) and len(self.saved) > 1 and not w.busy)
        self.pair.set_sensitive(not w.edits)
        self.list.set_sensitive(not w.busy)
        if not profile:
            self.message("Настройте сбор цен")

    def message(self, text):
        self.status.set_text(text)
        self.status.set_tooltip_text(text)

    def clear_pair(self):
        self.pair_rows.set_visible(False)
        while self.pair_rows.get_first_child():
            self.pair_rows.remove(self.pair_rows.get_first_child())

    def loaded(self):
        self.clear_pair()
        self.mark_current()
        p = self.saved.get(self.w.path)
        self.outputs.set_visible(False)
        if p:
            self.message(TEMPLATES[p["template"]])
        self.update()

    def templates(self):
        from gnome_files import templates

        templates(self.w)

    def edit_links(self):
        from gnome_files import LinksDialog

        LinksDialog(self.w, self.saved[self.w.path])

    def confirm_fill(self):
        dialog = Adw.AlertDialog(
            heading="Подобрать ссылки?",
            body="Программа синхронизирует артикулы и заполнит пустые ячейки выбранных магазинов в файле ссылок. Указанные ссылки и отметки «-» сохранятся. Понадобится Chrome.",
        )
        dialog.add_response("cancel", "Отмена")
        dialog.add_response("fill", "Подобрать")
        dialog.set_close_response("cancel")
        dialog.connect(
            "response", lambda _, r: self.launch("links") if r == "fill" else None
        )
        dialog.present(self.w)

    def configure(self):
        w = self.w
        source = w.source
        path = w.path
        keys = [c["key"] for c in source["columns"]]
        profile = self.saved.get(path, {})
        opts = {"root": profile.get("root", ""), "links": profile.get("links", "")}
        dialog = Adw.Dialog(
            title="Настройки мониторинга", content_width=620, content_height=680
        )
        overlay = Adw.ToastOverlay()
        dialog.set_child(overlay)
        layout = Adw.ToolbarView()
        overlay.set_child(layout)
        layout.add_top_bar(Adw.HeaderBar())
        page = Adw.PreferencesPage()
        layout.set_content(page)
        files = Adw.PreferencesGroup()
        page.add(files)
        name = Adw.EntryRow(title="Название", text=profile.get("name", Path(path).stem))
        files.add(name)
        apply = button("Сохранить мониторинг", lambda: save())
        apply.add_css_class("suggested-action")

        def picker(key, title):
            row = Adw.ActionRow(
                title=title,
                subtitle=opts[key] or "Не выбрано",
                use_markup=False,
                subtitle_lines=2,
                activatable=True,
            )
            row.add_suffix(Gtk.Image(icon_name="folder-open-symbolic"))

            def select(*_):
                chooser = Gtk.FileDialog(title=title)
                if key == "links":
                    books = Gtk.FileFilter(name="Книги Excel (.xlsx)")
                    books.add_suffix("xlsx")
                    filters = Gio.ListStore.new(Gtk.FileFilter)
                    filters.append(books)
                    chooser.set_filters(filters)
                    chooser.set_default_filter(books)

                def finish(obj, result):
                    try:
                        file = (
                            obj.select_folder_finish
                            if key == "root"
                            else obj.open_finish
                        )(result)
                    except GLib.Error as exc:
                        if not exc.matches(
                            Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED
                        ):
                            overlay.add_toast(Adw.Toast(title=str(exc)))
                        return
                    value = file.get_path()
                    if not value or (
                        key == "links"
                        and (not value.lower().endswith(".xlsx") or value == path)
                    ):
                        overlay.add_toast(
                            Adw.Toast(
                                title="Выберите локальную папку или отдельную книгу .xlsx"
                            )
                        )
                        return
                    opts[key] = value
                    row.set_subtitle(value)
                    validate()

                (chooser.select_folder if key == "root" else chooser.open)(
                    w, None, finish
                )

            row.connect("activated", select)
            files.add(row)
            return row

        picker("root", "Папка результатов")
        choices = [source["template"]]
        if source["table"] == "ТВ" and choices == ["all"]:
            choices.append(TV_SPB)
        template = Adw.ComboRow(
            title="Шаблон",
            model=Gtk.StringList.new([TEMPLATES[k] for k in choices]),
            sensitive=len(choices) > 1,
        )
        if len(choices) > 1:
            files.add(template)
        if profile.get("template") in choices:
            template.set_selected(choices.index(profile["template"]))
        links = picker("links", "Файл ссылок Excel")

        def create_links():
            from gnome_files import save_new, request

            def ready(path):
                opts["links"] = path
                links.set_subtitle(path)
                validate()

            filename = (
                "links_tv.xlsx" if source["table"] == "ТВ" else "links_smart.xlsx"
            )
            save_new(
                w,
                filename,
                lambda target: request("create", source=path, destination=target),
                ready,
            )

        create = Adw.ActionRow(title="Создать файл ссылок…", activatable=True)
        create.add_prefix(Gtk.Image(icon_name="list-add-symbolic"))
        create.connect("activated", lambda *_: create_links())
        files.add(create)
        awake = Adw.SwitchRow(
            title="Не засыпать во время сбора цен", active=bool(profile.get("awake"))
        )

        group = Adw.PreferencesGroup(
            title="Магазины",
            description="Для сбора нужен Google Chrome."
            + (
                " Ссылки М.Видео обновляются в выбранном файле."
                if "mvideo" in keys and source["table"] == "Смартфоны"
                else ""
            ),
        )
        page.add(group)
        switches = {}
        city = Adw.SwitchRow(
            title="Подтверждаю выбор города",
            subtitle="Каталог samsungstore. Учитывать только цены для Санкт-Петербурга.",
            active=profile.get("template") == TV_SPB,
        )
        files.add(city)

        automation = Adw.PreferencesGroup(
            title="Автоматизация",
            description="Сбор по местному времени в сеансе пользователя. Chrome может потребовать подтверждения. При закрытом окне используются сохранённые данные.",
        )
        page.add(automation)
        automation.add(awake)
        daily = Adw.SwitchRow(
            title="Собирать цены ежедневно", active=bool(profile.get("daily"))
        )
        at = Adw.EntryRow(
            title="Время сбора (ЧЧ:ММ)", text=profile.get("daily") or "09:00"
        )
        alert = Adw.SwitchRow(
            title="Уведомлять об изменении цены",
            subtitle="Рост или снижение относительно последней подтверждённой цены в том же магазине.",
            active=bool(profile.get("alert")),
        )
        percent = Adw.SpinRow.new_with_range(1, 100, 1)
        percent.set_title("Порог изменения, %")
        percent.set_value(profile.get("alert") or 5)
        for row in (daily, at, alert, percent):
            automation.add(row)

        def validate(*_):
            at.set_visible(daily.get_active())
            percent.set_visible(alert.get_active())
            valid_time = not daily.get_active() or bool(
                TIME.fullmatch(at.get_text().strip())
            )
            if valid_time:
                at.remove_css_class("error")
            else:
                at.add_css_class("error")
            spb = choices[template.get_selected()] == TV_SPB
            group.set_visible(not spb)
            links.set_visible(not spb)
            create.set_visible(not spb)
            city.set_visible(spb)
            if not name.get_text().strip():
                message = "Введите название мониторинга"
            elif not opts["root"]:
                message = "Выберите папку результатов"
            elif spb and not city.get_active():
                message = "Подтвердите выбор Санкт-Петербурга"
            elif not spb and not opts["links"]:
                message = "Выберите или создайте файл ссылок"
            elif not spb and not any(s.get_active() for s in switches.values()):
                message = "Выберите хотя бы один магазин"
            elif not valid_time:
                message = "Укажите время от 00:00 до 23:59"
            else:
                message = ""
            hint.set_text(message)
            hint.set_visible(bool(message))
            apply.set_sensitive(not message)

        actions = box(vertical=True)
        actions.set_margin_bottom(12)
        hint = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        actions.append(hint)
        actions.append(apply)
        layout.add_bottom_bar(actions)
        layout.set_bottom_bar_style(Adw.ToolbarStyle.RAISED)

        for c in source["columns"]:
            s = Adw.SwitchRow(
                title=c["name"], active=c["key"] in profile.get("stores", keys)
            )
            switches[c["key"]] = s
            group.add(s)
            s.connect("notify::active", validate)
        template.connect("notify::selected", validate)
        city.connect("notify::active", validate)
        name.connect("changed", validate)
        daily.connect("notify::active", validate)
        alert.connect("notify::active", validate)
        at.connect("changed", validate)

        def save():
            p = dict(
                opts,
                name=name.get_text().strip(),
                awake=awake.get_active(),
                daily=at.get_text().strip() if daily.get_active() else None,
                alert=int(percent.get_value()) if alert.get_active() else 0,
                table=source["table"],
                template=choices[template.get_selected()],
                stores=[key for key, s in switches.items() if s.get_active()],
            )
            dialog.close()
            w.load(path, profile=p)

        validate()
        dialog.present(w)

    def confirm_nosimo(self):
        dialog = Adw.AlertDialog(
            heading="Обновить цены НОСИМО?",
            body=(
                f"В книге «{Path(self.w.path).name}» цены из 1С заменятся ценами galaxystore.ru, даже для товаров не в наличии. "
                "Если карточки нет на сайте, запишется «-». При ошибке останется прежняя цена. "
                "Перед записью программа создаст резервную копию."
            ),
            body_use_markup=False,
        )
        dialog.add_response("cancel", "Отмена")
        dialog.add_response("update", "Обновить")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect(
            "response",
            lambda _, answer: self.launch("nosimo") if answer == "update" else None,
        )
        dialog.present(self.w)

    def launch(self, operation="prices", retry=None):
        w = self.w
        if self.stop_pair:
            self.stop_pair()
            return
        if self.stop:
            try:
                self.stop.touch()
            except OSError as exc:
                w.error(str(exc))
                return
            self.start.set_sensitive(False)
            self.message("Остановка и сохранение…")
            return
        if (
            w.busy
            or w.edits
            or not w.path
            or (operation != "nosimo" and w.path not in self.saved)
        ):
            return
        profile = dict(self.saved.get(w.path, {}))
        path = w.path
        if (
            operation != "nosimo"
            and profile.get("template") == "all"
            and profile.get("links")
        ):
            links = Path(profile["links"])
            if not links.is_file():
                toast = Adw.Toast(
                    title="Файл ссылок не найден", button_label="Настроить"
                )
                toast.connect(
                    "button-clicked",
                    lambda *_: (
                        self.configure()
                        if w.path == path and not w.busy and not w.edits
                        else None
                    ),
                )
                w.overlay.add_toast(toast)
                return
        if retry:
            profile["retry"] = retry
        if operation == "links":
            supported = [
                key
                for key in profile["stores"]
                if key in ("mvideo", "dns", "mts", "samsungstore")
            ]
            if not supported:
                w.error("Для выбранных магазинов подбор ссылок не требуется.")
                return
        self.clear_pair()
        self.operation = operation
        self.changed = 0
        folder = tempfile.TemporaryDirectory()
        self.stop = Path(folder.name) / "stop"
        w.busy = True
        w.open_button.set_sensitive(False)
        w.view.set_sensitive(False)
        self.update()
        self.start.set_label("Остановить")
        self.start.remove_css_class("suggested-action")
        self.start.set_sensitive(True)
        self.progress.set_show_text(False)
        self.progress.set_fraction(0)
        self.progress.set_visible(True)
        self.report = None
        self.outputs.set_visible(False)
        while self.outputs.get_first_child():
            self.outputs.remove(self.outputs.get_first_child())
        self.message("Подготовка…")
        self.resumed = 0
        self.missing = 0
        self.terminal = ""
        self.failure = ""
        self.notice = ""
        self.changes = ""
        self.stopped = False
        if profile.get("awake") and operation == "prices":
            self.inhibitor = w.get_application().inhibit(
                w,
                Gtk.ApplicationInhibitFlags.SUSPEND | Gtk.ApplicationInhibitFlags.IDLE,
                "Сбор цен",
            )
            if not self.inhibitor:
                w.overlay.add_toast(
                    Adw.Toast(title="Не удалось заблокировать переход в сон")
                )
        args = (w.path, profile, w.data["fingerprint"], self.stop)

        def run():
            error = ""
            try:

                def emit(event):
                    GLib.idle_add(self.event, event)

                path, profile, digest, stop = args
                if operation == "nosimo":
                    stream(
                        [
                            *worker("nosimo"),
                            "--file",
                            path,
                            "--json",
                            "--stop-file",
                            stop,
                            "--fingerprint",
                            digest,
                        ],
                        emit,
                    )
                elif operation == "links":
                    links = Path(profile["links"])
                    if not links.is_file() or links.samefile(path):
                        raise ValueError("Выберите отдельную книгу ссылок.")
                    if hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest:
                        raise ValueError(
                            "Исходная таблица изменилась. Откройте её заново."
                        )
                    from gnome_files import request

                    request("links", path=str(links), sheet=profile["table"])
                    stream(
                        [
                            *worker("fill_links"),
                            "--file",
                            path,
                            "--links",
                            links,
                            "--stores",
                            ",".join(supported),
                            "--only-empty",
                            "--json",
                            "--stop-file",
                            stop,
                        ],
                        emit,
                    )
                    if stop.exists():
                        emit({"type": "stopped"})
                else:
                    collect(*args, emit)
            except Exception as exc:
                error = str(exc)
            GLib.idle_add(self.finish, folder, error)

        threading.Thread(target=run, daemon=True).start()

    def output(self, label, path):
        def show():
            try:
                Gio.AppInfo.launch_default_for_uri(Path(path).as_uri(), None)
            except (ValueError, GLib.Error) as exc:
                self.w.error(str(exc))

        self.outputs.append(button(label, show))
        self.outputs.set_visible(True)

    def event(self, e):
        kind = e.get("type")
        if kind in ("plan", "item"):
            done, total = e.get("done", 0), e["total"]
            self.progress.set_fraction(min(1, done / max(1, total)))
            if self.start.get_sensitive():
                self.progress.set_show_text(True)
                self.progress.set_text(f"{done} из {total}")
                self.message(
                    " · ".join(filter(None, (e.get("store"), e.get("article"))))
                    or "Сбор цен…"
                )
        elif kind == "resumed":
            self.resumed = e["count"]
            self.w.overlay.add_toast(
                Adw.Toast(title=f"Восстановлено проверок: {self.resumed}")
            )
        elif kind == "retry_round" and self.start.get_sensitive():
            self.message(
                f"{e['store']} · повтор {e['round']} из {e['rounds']} · позиций: {e['count']}"
            )
        elif kind == "antibot" and e["active"]:
            self.message("Проверьте окно браузера · " + e["site"])
        elif kind == "stopped":
            self.stopped = True
        elif kind == "saved":
            self.changed = e["changed"]
            if self.operation != "prices":
                return
            self.report = e["path"]
            self.preview = button("Отчёт", lambda: self.w.show_report(self.report))
            self.preview.set_sensitive(False)
            self.outputs.append(self.preview)
            self.output("Excel", e["path"])
            self.message("Подготовка отчёта…")
        elif kind == "screenshot":
            self.output("PNG", e["path"])
        elif kind == "missing_links":
            self.missing = len(e["items"])
        elif kind == "changes":
            self.changes = e["message"]
        elif kind == "notice":
            self.notice = (self.notice + "\n" + e["message"]).strip()
        elif kind == "summary":
            if self.operation != "prices":
                self.terminal = (
                    "НОСИМО" if self.operation == "nosimo" else "Ссылки"
                ) + f" · изменено: {self.changed} · ошибок: {e['errors']}"
                return
            self.terminal = f"Сбор завершён · ошибок: {e['errors']}"
            if self.resumed:
                self.terminal += f" · восстановлено: {self.resumed}"
            if e.get("network_errors"):
                self.terminal += f" · сетевых: {e['network_errors']}"
                self.w.overlay.add_toast(
                    Adw.Toast(title="Проверьте сеть и повторите ошибки в отчёте")
                )
            if self.missing:
                self.terminal += f" · без ссылок: {self.missing}"
            self.output("Журнал", e["log"])
        elif kind == "nothing":
            self.failure = e.get(
                "message"
            ) or "Нет заданий. Проверьте ссылки и магазины. " + e.get("links", "")
        elif kind == "failure":
            self.failure = (
                e["message"] + " " + e.get("action", "") + "\n" + e.get("detail", "")
            )

    def finish(self, folder, error):
        self.stop = None
        folder.cleanup()
        w = self.w
        if self.inhibitor:
            w.get_application().uninhibit(self.inhibitor)
            self.inhibitor = 0
        if self.report:
            self.preview.set_sensitive(True)
        w.busy = False
        w.open_button.set_sensitive(True)
        w.view.set_sensitive(True)
        self.progress.set_visible(False)
        self.start.set_label("Собрать цены")
        self.start.add_css_class("suggested-action")
        self.update()
        failure = self.failure or error
        title = "Сбор остановлен" if self.stopped else self.terminal
        if failure or not title:
            title = "Сбор не завершён"
            w.error(failure or "Нет итогового события от сборщика.")
        elif self.notice:
            title = "Сбор завершён с предупреждением"
            w.error(self.notice)
        self.message(title)
        if self.operation == "nosimo" and not failure:
            w.load(w.path, completion=title)
        if self.changes or not w.is_active():
            note = Gio.Notification.new(title)
            body = self.saved.get(w.path, {}).get("name", Path(w.path).name)
            if self.changes:
                body += "\n" + self.changes
            note.set_body(body)
            w.get_application().send_notification("collection", note)
