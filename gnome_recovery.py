"""GNOME restore flow for the shared local history database."""

from datetime import datetime

from gi.repository import Adw, Gtk

from gnome_files import background
from gnome_history import DATABASE
from history_backup import copies, folder, restore


def show_backups(window):
    dialog = Adw.PreferencesDialog(title="Резервные копии истории")
    page = Adw.PreferencesPage()
    dialog.add(page)
    daily = Adw.PreferencesGroup(
        title="Последние дни сбора",
        description="Каждая копия содержит историю всех мониторингов. Файлы Excel и настройки не меняются.",
    )
    page.add(daily)
    old = Adw.PreferencesGroup(title="Перед восстановлением")
    page.add(old)

    def run(file, stat):
        wait = Adw.Dialog(
            title="Восстановление",
            can_close=False,
            child=Adw.StatusPage(
                title="Проверяем копию…", child=Gtk.Spinner(spinning=True)
            ),
        )
        wait.present(window)

        def done(_, error):
            wait.force_close()
            if error:
                window.error(error)
            else:
                dialog.close()
                window.overlay.add_toast(Adw.Toast(title="История восстановлена"))

        background(lambda: restore(DATABASE, file, stat), done)

    def confirm(_, file, title, stat):
        ask = Adw.AlertDialog(
            heading="Восстановить историю всех мониторингов?",
            body=f"Будет загружена копия от {title}. Текущий файл сохранится отдельно. Более поздние запуски останутся в нём.",
        )
        ask.add_response("cancel", "Отмена")
        ask.add_response("restore", "Восстановить")
        ask.set_response_appearance("restore", Adw.ResponseAppearance.DESTRUCTIVE)
        ask.set_close_response("cancel")
        ask.connect(
            "response",
            lambda _, choice: run(file, stat) if choice == "restore" else None,
        )
        ask.present(window)

    for group, files in [
        (daily, copies(DATABASE)),
        (old, sorted(folder(DATABASE).glob("before-*.sqlite3"), reverse=True)),
    ]:
        if not files:
            if group is daily:
                group.add(
                    Adw.ActionRow(
                        title="Пока нет копий",
                        subtitle="Первая копия появится после записи истории.",
                    )
                )
            else:
                group.set_visible(False)
        for file in files:
            try:
                stat = file.stat()
            except FileNotFoundError:
                continue
            title = datetime.fromtimestamp(stat.st_mtime).strftime("%d.%m.%Y %H:%M:%S")
            row = Adw.ActionRow(
                title=title, subtitle=f"{stat.st_size / 1024:.1f} КБ", activatable=True
            )
            row.add_suffix(Gtk.Image(icon_name="document-revert-symbolic"))
            row.connect("activated", confirm, file, title, stat)
            group.add(row)
    dialog.present(window)
