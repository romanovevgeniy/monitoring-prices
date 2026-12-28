"""Read-only comparison of two saved runs in the active GNOME monitor."""

from datetime import datetime
from pathlib import Path
import sqlite3

from gi.repository import Adw, Gio, GLib, GObject, Gtk
from config import STORES
from monitoring_templates import TEMPLATES
from price_history import History

DATABASE = Path(GLib.get_user_data_dir()) / "monitoring-prices" / "history.sqlite3"
STATUS = {
    "absent": "Не выбран",
    "missing": "Нет в наличии",
    "pending": "Не проверено",
    "error": "Ошибка",
    "unknown": "Не подтверждено",
}
FILTERS = [
    "Все позиции",
    "Цена изменилась",
    "Подешевело",
    "Подорожало",
    "Нет сравнения",
]


def money(value):
    whole, cents = divmod(abs(value), 100)
    text = f"{whole:,}".replace(",", " ")
    return text + (f",{cents:02d}" if cents else "") + " ₽"


def change(delta, base):
    sign = "+" if delta > 0 else "−" if delta < 0 else ""
    pct = f"{abs(delta) * 100 / base:.1f}".replace(".", ",")
    return f"{sign}{money(delta)} ({sign}{pct} %)"


def price(sample):
    status, value = sample
    return money(value) if value is not None else STATUS.get(status, "—")


def label(run):
    number, stamp, state = run
    date = datetime.fromisoformat(stamp).astimezone()
    suffix = {"partial": " · частично", "stopped": " · остановлен"}.get(state, "")
    return f"{date:%d.%m.%Y %H:%M:%S} · №{number}{suffix}"


class Row(GObject.Object):
    def __init__(self, article, store, old, new, delta, names):
        super().__init__()
        self.delta = delta
        self.store = store
        self.base = old[1]
        store = names.get(store, STORES.get(store, store))
        self.query = (article + " " + store).casefold()
        diff = "—"
        if delta is not None:
            diff = change(delta, self.base)
        self.values = (article, store, price(old), price(new), diff)


class HistoryDialog(Adw.Dialog):
    def __init__(self, source, data):
        super().__init__(title="История цен", content_width=880, content_height=610)
        self.set_size_request(350, 320)
        layout = Adw.ToolbarView()
        self.set_child(layout)
        layout.add_top_bar(
            Adw.HeaderBar(
                title_widget=Adw.WindowTitle(
                    title="История цен",
                    subtitle=data["filename"] + " · " + TEMPLATES[data["template"]],
                )
            )
        )
        self.names = {c["key"]: c["name"] for c in data["columns"]}
        self.source = source
        self.data = data
        self.bases = {r["article"]: r["base"] for r in data["rows"]}
        self.history = History(DATABASE, source, data["table"], data["template"])
        self.runs = self.history.runs()
        if not self.runs:
            layout.set_content(
                Adw.StatusPage(
                    title="Пока нет запусков",
                    icon_name="document-open-recent-symbolic",
                    description="После сбора здесь появятся цены. Для сравнения нужны два запуска с одним шаблоном.",
                )
            )
            return
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            margin_start=12,
            margin_end=12,
            margin_top=8,
            margin_bottom=12,
        )
        layout.set_content(page)
        self.single = len(self.runs) == 1
        dates = [label(r) for r in self.runs]
        self.old = Gtk.DropDown.new_from_strings(dates)
        self.new = Gtk.DropDown.new_from_strings(dates)
        self.old.set_selected(1 if not self.single else 0)
        selectors = Gtk.Box(spacing=10)
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 660sp"))
        bp.add_setter(selectors, "orientation", Gtk.Orientation.VERTICAL)
        self.add_breakpoint(bp)
        for title, selector in [
            ("Было", self.old),
            ("Запуск" if self.single else "Стало", self.new),
        ]:
            if selector is self.old and self.single:
                continue
            group = Gtk.Box(spacing=6, hexpand=True)
            group.append(Gtk.Label(label=title))
            selector.set_hexpand(True)
            group.append(selector)
            selectors.append(group)
        page.append(selectors)
        bar = Gtk.Box(spacing=8)
        self.search = Gtk.SearchEntry(
            placeholder_text="Артикул или магазин", hexpand=True
        )
        self.mode = Gtk.DropDown.new_from_strings(FILTERS)
        self.mode.set_visible(not self.single)
        bar.append(self.search)
        bar.append(self.mode)
        page.append(bar)
        self.extra = Gtk.MenuButton(
            icon_name="view-more-symbolic",
            tooltip_text="Фильтры и сортировка",
            visible=False,
        )
        bar.append(self.extra)
        popup = Gtk.Popover()
        self.extra.set_popover(popup)
        options = Gtk.Box(spacing=8)
        self.shop = Gtk.DropDown(hexpand=True, tooltip_text="Магазин")
        self.threshold = Gtk.DropDown.new_from_strings(
            ["Любая разница", "От 1 %", "От 5 %", "От 10 %", "От 20 %"]
        )
        self.threshold.set_tooltip_text("Изменение по модулю")
        self.order = Gtk.DropDown.new_from_strings(
            ["По артикулу", "По сумме изменения", "По проценту изменения"]
        )
        self.order.set_tooltip_text("Сортировка")
        for dropdown in (self.shop, self.threshold, self.order):
            options.append(dropdown)
            dropdown.connect("notify::selected", self.filter_rows)
        self.threshold.set_visible(not self.single)
        self.order.set_visible(not self.single)
        page.append(options)
        bp.add_setter(self.extra, "visible", True)

        def compact(*_):
            page.remove(options)
            bar.remove(self.mode)
            options.prepend(self.mode)
            options.set_orientation(Gtk.Orientation.VERTICAL)
            popup.set_child(options)

        def wide(*_):
            self.extra.popdown()
            popup.set_child(None)
            options.remove(self.mode)
            bar.append(self.mode)
            options.set_orientation(Gtk.Orientation.HORIZONTAL)
            page.insert_child_after(options, bar)

        bp.connect("apply", compact)
        bp.connect("unapply", wide)
        self.summary = Gtk.Label(xalign=0, wrap=True)
        self.summary.add_css_class("dim-label")
        page.append(self.summary)
        self.model = Gio.ListStore.new(Row)
        table = Gtk.ColumnView(
            model=Gtk.NoSelection(model=self.model), show_row_separators=True
        )
        for i, title in enumerate(
            [
                "Артикул",
                "Магазин",
                "Было",
                "Цена" if self.single else "Стало",
                "Изменение",
            ]
        ):
            if self.single and i in (2, 4):
                continue
            factory = Gtk.SignalListItemFactory()
            if i == 0:
                factory.connect("setup", self.setup_article)
            else:
                factory.connect(
                    "setup",
                    lambda _, item: item.set_child(
                        Gtk.Label(
                            xalign=0, selectable=True, margin_top=6, margin_bottom=6
                        )
                    ),
                )
            factory.connect("bind", self.bind_cell, i)
            table.append_column(
                Gtk.ColumnViewColumn(
                    title=title, factory=factory, expand=True, resizable=True
                )
            )
        self.results = Gtk.Stack(vexpand=True, hhomogeneous=False)
        self.results.add_named(Gtk.ScrolledWindow(child=table), "table")
        cards = Gtk.SignalListItemFactory()
        cards.connect("setup", self.setup_compact)
        cards.connect("bind", self.bind_compact)
        compact_list = Gtk.ListView(
            model=Gtk.NoSelection(model=self.model),
            factory=cards,
            show_separators=True,
            single_click_activate=True,
        )
        compact_list.connect(
            "activate", lambda _, pos: self.open_product(self.model.get_item(pos))
        )
        self.results.add_named(
            Gtk.ScrolledWindow(
                child=compact_list, hscrollbar_policy=Gtk.PolicyType.NEVER
            ),
            "list",
        )
        bp.add_setter(self.results, "visible-child-name", "list")
        page.append(self.results)
        self.search.connect("search-changed", self.filter_rows)
        self.mode.connect("notify::selected", self.filter_rows)
        for selector in (self.old, self.new):
            selector.connect("notify::selected", self.reload)
        self.reload()

    def setup_article(self, _, item):
        button = Gtk.Button(
            halign=Gtk.Align.START,
            css_classes=["flat", "link"],
            tooltip_text="Динамика цены товара",
        )

        button.connect("clicked", lambda *_: self.open_product(item.get_item()))
        item.set_child(button)

    def open_product(self, row):
        from gnome_product import show

        article = row.values[0]
        show(
            self.get_root(),
            self.source,
            self.data,
            article,
            self.bases.get(article),
            row.store,
        )

    def setup_compact(self, _, item):
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=3,
            margin_top=8,
            margin_bottom=8,
            margin_start=8,
            margin_end=8,
        )
        box.append(Gtk.Label(xalign=0, wrap=True, css_classes=["heading"]))
        box.append(Gtk.Label(xalign=0, wrap=True))
        box.append(Gtk.Label(xalign=0, wrap=True, css_classes=["caption"]))
        item.set_child(box)

    def bind_compact(self, _, item):
        row = item.get_item()
        article, store, old, new, diff = row.values
        heading = item.get_child().get_first_child()
        heading.set_text(f"{article} · {store}")
        heading.get_next_sibling().set_text(new if self.single else f"{old}  →  {new}")
        delta = item.get_child().get_last_child()
        delta.set_visible(not self.single)
        delta.set_text(diff if row.delta is not None else "Нет сравнения")

    def bind_cell(self, _, item, index):
        cell = item.get_child()
        row = item.get_item()
        if index == 0:
            cell.set_label(row.values[0])
            return
        cell.set_text(row.values[index])
        if index == 4:
            cell.set_css_classes(["heading"] if row.delta else ["dim-label"])

    def reload(self, *_):
        before = self.runs[self.old.get_selected()][0]
        after = self.runs[self.new.get_selected()][0]
        self.rows = []
        self.problem = ""
        if not self.single and before >= after:
            self.problem = "Выберите более ранний запуск в поле «Было»."
        else:
            try:
                self.rows = [
                    Row(article, store, old, new, delta, self.names)
                    for article, store, old, new, delta in self.history.compare(
                        before, after
                    )
                ]
            except sqlite3.Error as exc:
                self.problem = f"Не удалось прочитать историю. {exc}"
        current = self.shop.get_selected_item()
        selected = current.get_string() if current else None
        names = ["Все магазины"] + sorted({r.values[1] for r in self.rows})
        self.shop.set_model(Gtk.StringList.new(names))
        if selected in names:
            self.shop.set_selected(names.index(selected))
        self.filter_rows()

    def filter_rows(self, *_):
        query = self.search.get_text().casefold().strip()
        mode = self.mode.get_selected()
        visible = []
        shop = self.shop.get_selected_item()
        threshold = (0, 1, 5, 10, 20)[self.threshold.get_selected()]
        for row in self.rows:
            d = row.delta
            if self.shop.get_selected() and shop and row.values[1] != shop.get_string():
                continue
            if threshold and (d is None or abs(d) * 100 < threshold * row.base):
                continue
            if (
                query in row.query
                and (True, bool(d), (d or 0) < 0, (d or 0) > 0, d is None)[mode]
            ):
                visible.append(row)
        order = self.order.get_selected()
        if order:
            visible.sort(
                key=lambda r: (
                    -1
                    if r.delta is None
                    else abs(r.delta) / (r.base if order == 2 else 1)
                ),
                reverse=True,
            )
        self.model.splice(0, self.model.get_n_items(), visible)
        if self.problem:
            text = self.problem
        elif not visible:
            text = "Нет совпадений. Измените запрос или фильтр."
        elif self.single:
            text = f"Позиций: {len(visible)}. После второго запуска появится сравнение."
        else:
            down = sum((r.delta or 0) < 0 for r in visible)
            up = sum((r.delta or 0) > 0 for r in visible)
            same = sum(r.delta == 0 for r in visible)
            text = f"Подешевело: {down}   ·   Подорожало: {up}   ·   Без\u00a0изменений:\u00a0{same}   ·   Нет\u00a0сравнения:\u00a0{len(visible) - up - down - same}"
        self.summary.set_text(text)
