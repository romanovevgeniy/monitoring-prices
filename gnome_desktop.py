"""Desktop entry points and keyboard help for the GNOME frontend."""

from pathlib import Path

from gi.repository import Adw, Gdk, Gio, Gtk

APP_ID = "io.github.romanovevgeniy.MonitoringPrices"
ICONS = Path(__file__).resolve().parent / "assets"


def about(window):
    Adw.AboutDialog(
        application_name="Мониторинг цен",
        application_icon="gnome-monitoring",
        comments="Сравнение цен магазинов с ценами НОСИМО. Экспериментальная версия для GNOME.",
        website="https://github.com/romanovevgeniy/monitoring-prices",
    ).present(window)


def shortcuts(window):
    dialog = Adw.Dialog(title="Сочетания клавиш", content_width=460, content_height=520)
    layout = Adw.ToolbarView()
    layout.add_top_bar(Adw.HeaderBar())
    dialog.set_child(layout)
    page = Adw.PreferencesPage()
    layout.set_content(page)
    group = Adw.PreferencesGroup()
    page.add(group)
    for label, key in window.commands.values():
        row = Adw.ActionRow(title=label)
        row.add_suffix(Gtk.ShortcutLabel(accelerator=key))
        group.add(row)
    dialog.present(window)


def setup(window, app):
    window.commands = {}
    monitor = window.monitor

    def activate(widget):
        if widget.get_visible() and widget.is_sensitive():
            widget.activate()

    for name, label, key, action in (
        ("open", "Открыть таблицу", "<Control>o", window.choose),
        (
            "new",
            "Создать из шаблона",
            "<Control>n",
            lambda: (
                monitor.templates() if not window.busy and not window.edits else None
            ),
        ),
        ("save", "Сохранить цены", "<Control>s", window.save),
        ("find", "Найти артикул", "<Control>f", window.search.grab_focus),
        (
            "sidebar",
            "Показать или скрыть мониторинги",
            "F9",
            lambda: monitor.split.set_show_sidebar(
                not monitor.split.get_show_sidebar()
            ),
        ),
        (
            "history",
            "История цен",
            "<Control>h",
            lambda: activate(monitor.history) if window.path else None,
        ),
        (
            "settings",
            "Настроить мониторинг",
            "<Control>comma",
            lambda: activate(monitor.settings) if window.path else None,
        ),
        (
            "shortcuts",
            "Сочетания клавиш",
            "<Control>question",
            lambda: shortcuts(window),
        ),
        ("close", "Закрыть окно", "<Control>w", window.close),
    ):
        window.commands[name] = (label, key)
        item = Gio.SimpleAction.new(name, None)

        def triggered(*_, fn=action):
            if window.get_visible_dialog() is None:
                fn()

        item.connect("activate", triggered)
        window.add_action(item)
        app.set_accels_for_action("win." + name, [key])
    window.commands["menu"] = ("Главное меню", "F10")
    drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
    drop.connect("drop", lambda _, value, x, y: open_files(window, value.get_files()))
    window.add_controller(drop)


def open_files(window, files):
    if window.busy or window.get_visible_dialog():
        window.overlay.add_toast(
            Adw.Toast(title="Завершите текущую операцию перед открытием книги")
        )
        return False
    path = files[0].get_path() if len(files) == 1 else None
    if not path or Path(path).suffix.lower() != ".xlsx" or not Path(path).is_file():
        window.error("Выберите один локальный файл Excel с расширением .xlsx.")
        return False
    window.monitor.open(path)
    return True


def application(window_type):
    app = Adw.Application(
        application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN
    )

    def present(application):
        window = application.get_active_window() or window_type(application)
        window.present()
        return window

    app.connect("activate", present)
    app.connect("open", lambda a, files, *_: open_files(present(a), files))
    return app
