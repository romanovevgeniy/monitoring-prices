import tempfile
import os

config_dir = tempfile.TemporaryDirectory()
os.environ["XDG_CONFIG_HOME"] = config_dir.name
os.environ["XDG_DATA_HOME"] = config_dir.name
from pathlib import Path
from desktop_gnome import Adw, Gio, GLib, Gtk, Window, workbook
import shutil, time

app = Adw.Application(
    application_id="io.github.romanovevgeniy.Test",
    flags=Gio.ApplicationFlags.NON_UNIQUE,
)
app.register()
w = Window(app)


def spin():
    end = time.monotonic() + 0.4
    deadline = end + 25
    while time.monotonic() < end or w.busy:
        assert time.monotonic() < deadline
        GLib.MainContext.default().iteration(False)
        time.sleep(0.001)


def entries(widget, kind=Gtk.Entry):
    if isinstance(widget, kind):
        yield widget
    child = widget.get_first_child()
    while child:
        yield from entries(child, kind)
        child = child.get_next_sibling()


with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "Тест.xlsx"
    shutil.copy(next(Path("Таблицы").glob("*СПБ*")), f)
    import gnome_desktop

    w.present()
    assert gnome_desktop.open_files(w, [Gio.File.new_for_path(str(f))])
    spin()
    assert w.path == str(f)
    w.set_default_size(440, 620)
    spin()
    assert w.open_button.get_icon_name() == "document-open-symbolic"
    assert w.monitor.split.get_collapsed()
    w.set_default_size(1030, 700)
    spin()
    assert w.open_button.get_label() == "Открыть…"
    assert w.monitor.settings.get_label() == "Настроить"
    w.lookup_action("shortcuts").activate(None)
    spin()
    assert w.get_visible_dialog().get_title() == "Сочетания клавиш"
    w.get_visible_dialog().close()
    spin()
    gnome_desktop.about(w)
    spin()
    assert isinstance(w.get_visible_dialog(), Adw.AboutDialog)
    w.get_visible_dialog().close()
    spin()
    from gnome_files import request, copy_template
    from unittest.mock import patch

    def fake_nosimo(cmd, emit):
        assert "nosimo.py" in str(cmd[1])
        emit(dict(type="saved", changed=0, path=str(f)))
        emit(dict(type="summary", errors=0))

    with patch("gnome_monitor.stream", fake_nosimo):
        w.monitor.launch("nosimo")
        spin()
        assert "НОСИМО" in w.monitor.status.get_text()
    first = w.data["rows"][0]
    article_button = next(
        b for b in entries(w.view, Gtk.Button) if b.get_label() == first["article"]
    )
    article_button.emit("clicked")
    spin()
    product = w.get_visible_dialog()
    assert product.article == first["article"] and not product.series
    assert product.base == int(first["base"]) * 100
    product.close()
    spin()
    w.monitor.templates()
    spin()
    w.get_visible_dialog().close()
    spin()
    r = w.data["rows"][12]
    w.search.set_text(r["article"])
    spin()
    e = next((e for e in entries(w.view) if e.source == r))
    e.set_text("12345")
    w.mode.set_selected(2)
    spin()
    assert w.edits == {r["row"]: "12345"}, w.edits
    w.save()
    spin()
    assert w.data["rows"][12]["base"] == "12345"
    w.mode.set_selected(0)
    w.search.set_text("")
    spin()
    try:
        workbook(f, dict(fingerprint="bad", edits=[]))
    except ValueError as ex:
        assert "изменена" in str(ex)
    else:
        raise AssertionError
    w.monitor.configure()
    spin()
    assert any(
        label.get_text() == "Выберите папку результатов"
        for label in entries(w.get_visible_dialog(), Gtk.Label)
    )
    w.get_visible_dialog().close()
    spin()
    import subprocess
    import gnome_monitor
    import gnome_jobs

    phone = Path(d) / "Телефоны.xlsx"
    copy_template(next(Path("Таблицы").glob("*смартфоны*")), phone)
    w.set_default_size(420, 620)
    w.load(phone)
    spin()
    assert w.store.get_visible() and not w.monitor.start.get_visible()
    assert w.monitor.settings.has_css_class("suggested-action")
    columns = w.view.get_columns()
    w.mode.set_selected(3)
    w.store.set_selected(1)
    spin()
    assert columns.get_n_items() == 3 and columns.get_item(2).get_title() == "Цена"
    assert w.filtered.get_n_items() == sum(
        row["statuses"][1]["code"] not in ("fresh", "unavailable")
        for row in w.data["rows"]
    )
    w.load(f)
    spin()
    assert not w.store.get_visible() and columns.get_item(2).get_visible()
    w.load(phone)
    spin()
    w.set_default_size(1030, 700)
    spin()
    assert not w.store.get_visible()
    assert columns.get_n_items() == len(w.data["columns"]) + 2
    links = Path(d) / "Выбранные.xlsx"
    subprocess.run(
        [
            gnome_jobs.PYTHON,
            "-c",
            """
from openpyxl import Workbook
import sys
book=Workbook()
book.active.title='Смартфоны'
book.active.append(['Артикул','Модель','М.Видео','DNS','МТС'])
book.active.append([sys.argv[2],None,None,None,'-'])
book.save(sys.argv[1])
""",
            links,
            workbook(phone)["rows"][0]["article"],
        ],
        check=True,
    )
    profile = dict(
        name="Телефоны",
        root=d,
        links=str(links),
        table="Смартфоны",
        stores=["mts"],
        template="all",
    )
    w.load(phone, profile=profile)
    spin()
    assert len(w.data["columns"]) == 1 and w.data["columns"][0]["key"] == "mts"
    w.monitor.show_history()
    spin()
    assert not w.get_visible_dialog().runs
    w.get_visible_dialog().close()
    spin()
    created = Path(d) / "new.xlsx"
    request("create", source=str(phone), destination=str(created))
    assert request("links", path=str(created), sheet="Смартфоны")["rows"]
    w.monitor.edit_links()
    spin()
    dialog = w.get_visible_dialog()
    for _ in range(12):
        if not dialog.pending:
            break
        spin()
    assert not dialog.pending
    dialog.entry.set_text("https://example.org/item")
    dialog.save()
    for _ in range(12):
        if not dialog.pending:
            break
        spin()
    assert not dialog.pending
    assert (
        request("links", path=str(links), sheet="Смартфоны")["rows"][0][4]
        == "https://example.org/item"
    )
    w.monitor.launch()
    spin()
    print(w.monitor.status.get_text(), w.monitor.failure)
    assert w.monitor.terminal and not w.monitor.failure
    from history_backup import copies, folder

    assert len(copies(gnome_jobs.DATABASE)) == 1
    w.monitor.show_backups()
    spin()
    recovery = w.get_visible_dialog()
    assert recovery.get_title() == "Резервные копии истории"
    next(row for row in entries(recovery, Adw.ActionRow) if row.get_activatable()).emit(
        "activated"
    )
    spin()
    confirm = w.get_visible_dialog()
    assert isinstance(confirm, Adw.AlertDialog)
    # Activate the actual button so Adwaita closes the confirmation before
    # the response handler presents the next dialog.
    next(b for b in entries(confirm, Gtk.Button)
         if b.get_label() == "Восстановить").emit("clicked")
    for _ in range(8):
        spin()
        if not w.get_visible_dialog():
            break
    assert next(folder(gnome_jobs.DATABASE).glob("before-*.sqlite3")).is_file()
    assert w.get_visible_dialog() is None, w.get_visible_dialog().get_title()
    w.show_report(w.monitor.report)
    spin()
    dialog = w.get_visible_dialog()
    deadline=time.monotonic()+15
    while isinstance(dialog.get_child().get_content(),Gtk.Spinner):
        assert time.monotonic()<deadline, "Превышено время загрузки отчёта"
        spin()
    assert isinstance(dialog.get_child().get_content(), Gtk.Box)
    dialog.close()
    spin()
    assert (
        next(Path(d).glob("*/Ссылки/Выбранные.xlsx")).read_bytes() == links.read_bytes()
    )
    assert next(Path(d).glob("*/Смартфоны/Телефоны.xlsx")).is_file()
    assert next(Path(d).glob("*/Логи/*.csv")).is_file()
    w.monitor.show_history()
    spin()
    dialog = w.get_visible_dialog()
    assert dialog.single and dialog.model.get_n_items() == 99
    dialog.close()
    spin()
    from price_history import save_snapshot

    # Two synthetic price observations exercise the comparison UI without network access.
    for amount in (12345, 11990):
        save_snapshot(
            gnome_jobs.DATABASE,
            dict(
                source=str(phone),
                table="Смартфоны",
                template="all",
                records=[
                    dict(
                        article="TEST",
                        store="mts",
                        value=amount,
                        status="ok",
                        checkedAt="2026-01-01T12:00:00+07:00",
                    )
                ],
            ),
            {"mts": [("Смартфоны", 2, "TEST")]},
            "done",
        )
    w.monitor.show_history()
    spin()
    dialog = w.get_visible_dialog()
    assert dialog.model.get_item(0).delta == -35500
    dialog.threshold.set_selected(2)
    assert dialog.model.get_n_items() == 0
    dialog.threshold.set_selected(1)
    assert dialog.model.get_n_items() == 1
    dialog.threshold.set_selected(0)
    from gnome_product import ProductDialog

    spin()
    article_button = next(
        b for b in entries(dialog, Gtk.Button) if b.get_label() == "TEST"
    )
    article_button.emit("clicked")
    spin()
    product = w.get_visible_dialog()
    assert isinstance(product, ProductDialog)
    assert len(product.chart.xs) == 2
    assert product.chart.index == 1 and not product.next.get_sensitive()
    product.previous.emit("clicked")
    assert product.chart.index == 0 and not product.previous.get_sensitive()
    assert "12 345 ₽" in product.detail.get_text()
    assert product.chart.nearest(product.chart.xs[-1]) == 1
    assert product.base is None
    product.period.set_selected(0)
    assert product.series["mts"][-1].amount == 1199000
    product.close()
    spin()
    w.set_default_size(420, 620)
    spin()
    assert dialog.results.get_visible_child_name() == "list"
    dialog.mode.set_selected(3)
    assert dialog.model.get_n_items() == 0
    dialog.mode.set_selected(2)
    assert dialog.model.get_n_items() == 1
    w.set_default_size(1030, 700)
    spin()
    assert dialog.results.get_visible_child_name() == "table"
    dialog.old.set_selected(0)
    assert dialog.model.get_n_items() == 0
    dialog.close()
    spin()

    def fake_links(cmd, emit):
        assert "fill_links.py" in str(cmd[1])
        assert "--only-empty" in cmd and cmd[cmd.index("--stores") + 1] == "mts"
        emit(dict(type="saved", changed=0, path=str(links)))
        emit(dict(type="summary", errors=0))

    with patch("gnome_monitor.stream", fake_links):
        w.monitor.launch("links")
        spin()
        assert "Ссылки" in w.monitor.status.get_text()

    other = Window(app)
    other.present()
    w.close()
    w = other
    assert w.monitor.saved[str(phone)] == profile
    w.monitor.open(str(phone))
    spin()
    assert w.monitor.rows[str(phone)].current.get_visible()
    with patch.dict(w.monitor.saved, {
        str(Path(d) / f"test-{i}.xlsx"): dict(profile, name=f"Тест {i}")
        for i in range(3)
    }):
        w.monitor.rebuild()
        assert w.monitor.find.get_visible()
        w.monitor.find.set_text("TEST-2")
        spin()
        assert sum(row.get_visible() for row in w.monitor.rows.values()) == 1
        w.monitor.find.set_text("нет совпадений")
        spin()
        assert w.monitor.no_matches.get_visible()
    w.monitor.rebuild()
    assert not w.monitor.find.get_visible()
    assert w.monitor.rows[str(phone)].get_visible()
    with patch.object(w, "load") as reload_book, patch.object(w, "confirm") as discard:
        with patch.dict(w.edits, {2: "12500"}):
            w.monitor.open_profile(str(phone))
        reload_book.assert_not_called()
        discard.assert_not_called()
    assert w.monitor.start.get_sensitive()
    assert [col["key"] for col in w.data["columns"]] == ["mts"]

    with patch.dict(w.monitor.saved[str(phone)], links=str(Path(d) / "missing.xlsx")):
        w.monitor.launch()
        assert not w.busy and w.monitor.stop is None

    def wait_for_stop(path, settings, digest, stop, emit):
        deadline = time.monotonic() + 3
        while not stop.exists():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        emit({"type": "stopped", "done": 0, "total": 1})

    with patch("gnome_jobs.stream") as command:
        report = str(next(Path(d).glob("*/Смартфоны/Телефоны.xlsx")))
        gnome_monitor.collect(
            str(phone),
            dict(profile, retry=report),
            w.data["fingerprint"],
            Path(d) / "stop",
            lambda event: None,
        )
        assert command.call_args.args[0][-2:] == ["--retry-report", report]
    w.monitor.saved[str(phone)]["awake"] = True
    with (
        patch.object(gnome_monitor, "collect", wait_for_stop),
        patch.object(app, "inhibit", return_value=123) as inhibit,
        patch.object(app, "uninhibit") as release,
    ):
        w.monitor.launch()
        assert w.busy and not w.view.get_sensitive()
        w.monitor.event(dict(type="item", done=3, total=12, store="МТС", article="TEST"))
        assert w.monitor.progress.get_text() == "3 из 12"
        assert w.monitor.progress.get_fraction() == 0.25
        assert w.monitor.status.get_text() == "МТС · TEST"
        w.monitor.launch()
        spin()
        inhibit.assert_called_once()
        release.assert_called_once_with(123)
        assert w.monitor.stopped and w.view.get_sensitive()
        assert w.monitor.status.get_text() == "Сбор остановлен"
    import gnome_pair
    import threading

    second = str(Path(d) / "second.xlsx")
    both = threading.Barrier(2, timeout=5)
    flags = {}

    def pair_worker(path, settings, digest, stop, emit):
        flags[path] = stop
        both.wait()
        emit(dict(type="item", store="МТС", article="TEST", price=123, done=1, total=2))
        if path == second:
            wait_for_stop(path, settings, digest, stop, emit)
        else:
            emit({"type": "summary", "errors": 0, "log": str(Path(d) / "test.csv")})

    with patch.dict(w.monitor.saved, {second: dict(profile, name="Вторая", links="")}), patch.object(
        gnome_pair, "collect", pair_worker
    ):
        w.monitor.update()
        assert w.monitor.pair.get_visible()
        w.monitor.pair.emit("clicked")
        dialog = w.get_visible_dialog()
        dialog.emit("response", "start")
        dialog.close()
        assert w.busy
        w.monitor.pair_rows.get_last_child().get_last_child().emit("clicked")
        spin()
        assert len(set(flags.values())) == 2
        prices = w.monitor.pair_rows.get_first_child().get_first_child().get_next_sibling()
        assert prices.get_sensitive()
        prices.popup()
        spin()
        assert any("123 ₽" in item.get_text() for item in entries(prices.get_popover(), Gtk.Label))
        prices.popdown()
        assert "Готово" in w.monitor.pair_rows.get_first_child().get_first_child().get_text()
        assert "Остановлено" in w.monitor.pair_rows.get_last_child().get_first_child().get_text()
        assert w.monitor.stop is None and w.view.get_sensitive()
        with patch.object(gnome_pair, "collect", wait_for_stop):
            gnome_pair.start(w.monitor, second)
            w.monitor.launch()
            spin()
            for row in (w.monitor.pair_rows.get_first_child(), w.monitor.pair_rows.get_last_child()):
                assert "Остановлено" in row.get_first_child().get_text()
        assert not w.busy and w.monitor.stop_pair is None

    with patch("gnome_schedule.systemctl") as ctl:
        w.monitor.configure()
        spin()
        dialog = w.get_visible_dialog()
        toggles = {item.get_title(): item for item in entries(dialog, Adw.SwitchRow)}
        toggles["Собирать цены ежедневно"].set_active(True)
        toggles["Уведомлять об изменении цены"].set_active(True)
        field = next(
            item
            for item in entries(dialog, Adw.EntryRow)
            if item.get_title().startswith("Время")
        )
        field.set_text("26:00")
        apply = next(
            item
            for item in entries(dialog, Gtk.Button)
            if item.get_label() == "Сохранить мониторинг"
        )
        assert not apply.get_sensitive()
        assert any(
            label.get_text() == "Укажите время от 00:00 до 23:59"
            for label in entries(dialog, Gtk.Label)
        )
        field.set_text("08:15")
        next(entries(dialog, Adw.SpinRow)).set_value(7)
        assert apply.get_sensitive()
        apply.emit("clicked")
        spin()
        assert w.monitor.saved[str(phone)]["daily"] == "08:15"
        assert w.monitor.saved[str(phone)]["alert"] == 7
        assert ctl.call_args.args[0] == "restart"
        w.monitor.confirm_forget(str(phone))
        spin()
        prompt = w.get_visible_dialog()
        assert "08:15" in prompt.get_body()
        prompt.close()
        spin()
        assert str(phone) in w.monitor.saved
        w.monitor.confirm_forget(str(phone))
        spin()
        w.get_visible_dialog().emit("response", "remove")
        spin()
        assert not w.monitor.saved
        assert any(call.args[0] == "disable" for call in ctl.call_args_list)
    w.close()
