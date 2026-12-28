"""Product analytics for the active source workbook and template."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
import math
import sqlite3

import gi

gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, Gtk, PangoCairo

from config import STORES
from gnome_history import DATABASE, STATUS, money, change
from price_history import History, statistics

PERIODS = (7, 30, 90)


def base_price(value):
    try:
        number = Decimal(str(value))
        if number.is_finite() and 0 < number <= 1_000_000_000:
            return int(number * 100) or None
    except InvalidOperation:
        pass
    return None


def checked_at(sample):
    try:
        when = datetime.fromisoformat(sample.checked).astimezone()
    except ValueError:
        return f"Запуск {sample.stamp:%d.%m.%Y %H:%M}"
    return f"{when:%d.%m.%Y %H:%M}"


class Chart(Gtk.DrawingArea):
    """One tick per monitoring run. A failed check breaks the line."""

    def __init__(self, select):
        super().__init__(content_height=175, hexpand=True)
        self.samples = []
        self.index = None
        click = Gtk.GestureClick()
        click.connect(
            "released", lambda _, n, x, y: select(self.nearest(x)) if self.xs else None
        )
        self.add_controller(click)
        self.set_cursor_from_name("pointer")
        self.xs = []
        self.set_draw_func(self.draw_prices)
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self.tooltip)

    def nearest(self, x):
        return min(range(len(self.xs)), key=lambda j: abs(self.xs[j] - x))

    def tooltip(self, _, x, y, keyboard, tip):
        if not self.xs or keyboard:
            return False
        i = self.nearest(x)
        s = self.samples[i]
        label = money(s.amount) if s.amount else STATUS.get(s.status, "—")
        tip.set_text(f"№{s.run} · {checked_at(s)}\n{label}")
        return True

    def set_samples(self, samples):
        self.samples = samples
        self.xs = []
        self.queue_draw()

    def draw_prices(self, area, ctx, width, height):
        samples = self.samples
        stats = statistics(samples)
        if not stats:
            return
        low, _, high, _ = stats
        color = self.get_style_context().get_color()
        found, accent = self.get_style_context().lookup_color("accent_color")

        def ink(c, alpha=1):
            ctx.set_source_rgba(c.red, c.green, c.blue, alpha)

        def label(text, x, y, align=0):
            layout = self.create_pango_layout(text)
            w, h = layout.get_pixel_size()
            ctx.move_to(x - align * w, y - h / 2)
            ink(color, 0.8)
            PangoCairo.show_layout(ctx, layout)

        left = (
            max(
                self.create_pango_layout(money(v)).get_pixel_size()[0]
                for v in (high, low)
            )
            + 14
        )
        right = max(width - 10, left + 1)
        top, bottom = 16, height - 38

        def pos(value):
            return (
                (top + bottom) / 2
                if high == low
                else bottom - (bottom - top) * (value - low) / (high - low)
            )

        for value in dict.fromkeys([low, high]):
            y = pos(value)
            ink(color, 0.18)
            ctx.set_line_width(1)
            ctx.move_to(left, y)
            ctx.line_to(right, y)
            ctx.stroke()
            label(money(value), left - 10, y, 1)
        n = len(samples)
        self.xs = [
            left + (right - left) * i / (n - 1) if n > 1 else (right + left) / 2
            for i in range(n)
        ]

        def tick(s):
            return f"№{s.run} · {s.stamp:%d.%m}" if width > 450 else f"№{s.run}"

        label(tick(samples[0]), self.xs[0], height - 13, 0 if n > 1 else 0.5)
        if n > 1:
            label(tick(samples[-1]), right, height - 13, 1)
        if self.index is not None:
            x = self.xs[self.index]
            ink(color, 0.45)
            ctx.set_dash([3, 4])
            ctx.move_to(x, top - 6)
            ctx.line_to(x, bottom + 6)
            ctx.stroke()
            ctx.set_dash([])
        ink(accent if found else color)
        ctx.new_path()
        ctx.set_line_width(2.5)
        for x, s in zip(self.xs, samples):
            if s.amount is None:
                ctx.new_sub_path()
            else:
                ctx.line_to(x, pos(s.amount))
        ctx.stroke()
        for i, (x, s) in enumerate(zip(self.xs, samples)):
            if i == self.index and s.amount:
                ctx.set_line_width(1.5)
                ctx.arc(x, pos(s.amount), 7, 0, math.tau)
                ctx.stroke()
            if s.amount:
                ctx.arc(x, pos(s.amount), 3.5 if n < 60 else 2, 0, math.tau)
                ctx.fill()


class ProductDialog(Adw.Dialog):
    def __init__(self, source, data, article, base, store=None):
        super().__init__(title=article, content_width=700, content_height=670)
        self.history = History(DATABASE, source, data["table"], data["template"])
        self.article = article
        self.base = base_price(base)
        self.selected = store
        self.names = {c["key"]: c["name"] for c in data["columns"]}
        layout = Adw.ToolbarView()
        self.set_child(layout)
        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle(title=article, subtitle=data["filename"])
        )
        layout.add_top_bar(header)
        panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=8,
            margin_bottom=16,
            margin_start=16,
            margin_end=16,
        )
        layout.set_content(
            Gtk.ScrolledWindow(child=panel, hscrollbar_policy=Gtk.PolicyType.NEVER)
        )
        self.period = Gtk.DropDown.new_from_strings(["7 дней", "30 дней", "90 дней"])
        self.period.set_selected(1)
        self.period.set_tooltip_text("Период наблюдений")
        self.store = Gtk.DropDown(hexpand=True, tooltip_text="Магазин на графике")
        bar = Gtk.Box(spacing=8)
        bar.append(self.store)
        bar.append(self.period)
        panel.append(bar)
        self.info = Gtk.Label(xalign=0, wrap=True, css_classes=["heading"])
        panel.append(self.info)
        self.chart = Chart(self.select_sample)
        panel.append(self.chart)
        self.navigation = Gtk.Box(spacing=8)
        self.previous = Gtk.Button(
            icon_name="go-previous-symbolic", tooltip_text="Предыдущая проверка"
        )
        self.next = Gtk.Button(
            icon_name="go-next-symbolic", tooltip_text="Следующая проверка"
        )
        self.previous.connect(
            "clicked", lambda *_: self.select_sample(self.chart.index - 1)
        )
        self.next.connect(
            "clicked", lambda *_: self.select_sample(self.chart.index + 1)
        )
        self.detail = Gtk.Label(
            hexpand=True, wrap=True, justify=Gtk.Justification.CENTER
        )
        for widget in (self.previous, self.detail, self.next):
            self.navigation.append(widget)
        panel.append(self.navigation)
        self.stats = Gtk.Label(xalign=0, wrap=True)
        panel.append(self.stats)
        self.comparison = Adw.PreferencesGroup(
            title="Последняя проверка каждого магазина"
        )
        panel.append(self.comparison)
        self.list = Gtk.ListBox(
            selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"]
        )
        self.comparison.add(self.list)
        self.period.connect("notify::selected", self.reload)
        self.store.connect("notify::selected", self.refresh)
        self.reload()

    def reload(self, *_):
        error = None
        try:
            self.series = self.history.product(
                self.article, PERIODS[self.period.get_selected()]
            )
        except (OSError, ValueError, sqlite3.Error) as exc:
            self.series = {}
            error = f"Не удалось прочитать историю. {exc}"
        while self.list.get_first_child():
            self.list.remove(self.list.get_first_child())
        self.keys = sorted(
            self.series, key=lambda key: (self.series[key][-1].amount or math.inf, key)
        )
        self.comparison.set_visible(bool(self.keys))
        self.store.set_visible(bool(self.keys))
        self.stats.set_visible(bool(self.keys))
        if not self.keys:
            self.navigation.set_visible(False)
            self.chart.set_visible(False)
            self.info.set_text(
                error
                or "За этот период проверок нет. Выберите другой период или запустите сбор цен."
            )
            return
        target = self.keys.index(self.selected) if self.selected in self.keys else 0

        def name(key):
            return self.names.get(key, STORES.get(key, key))

        self.store.set_model(Gtk.StringList.new([name(k) for k in self.keys]))
        self.store.set_selected(target)
        self.comparison.set_description(
            f"Разница с сохранённой ценой НОСИМО ({money(self.base)})."
            if self.base
            else "Нет сохранённой цены НОСИМО для сравнения."
        )
        for i, key in enumerate(self.keys):
            sample = self.series[key][-1]
            title = (
                money(sample.amount)
                if sample.amount
                else STATUS.get(sample.status, "—")
            )
            subtitle = checked_at(sample)
            if self.base and sample.amount:
                subtitle += "  ·  " + change(sample.amount - self.base, self.base)
            row = Adw.ActionRow(
                title=name(key), subtitle=subtitle, activatable=True, use_markup=False
            )
            row.add_suffix(Gtk.Label(label=title, css_classes=["heading"]))
            row.connect("activated", lambda _, index=i: self.store.set_selected(index))
            self.list.append(row)
        self.refresh()

    def select_sample(self, index):
        samples = self.chart.samples
        if not 0 <= index < len(samples):
            return
        self.chart.index = index
        self.previous.set_sensitive(index > 0)
        self.next.set_sensitive(index < len(samples) - 1)
        sample = samples[index]
        value = (
            money(sample.amount) if sample.amount else STATUS.get(sample.status, "—")
        )
        self.detail.set_text(f"№{sample.run} · {checked_at(sample)} · {value}")
        self.chart.queue_draw()

    def refresh(self, *_):
        i = self.store.get_selected()
        if i >= len(self.keys):
            return
        self.selected = self.keys[i]
        samples = self.series[self.selected]
        stats = statistics(samples)
        self.chart.set_visible(bool(stats))
        self.chart.set_samples(samples)
        self.navigation.set_visible(len(samples) > 1 or not stats)
        self.select_sample(len(samples) - 1)
        if not stats:
            self.info.set_text("Нет подтверждённых цен")
            self.stats.set_text("Проверок за период: " + str(len(samples)))
            return
        low, average, high, count = stats
        last = next(s for s in reversed(samples) if s.amount)
        self.info.set_text(
            f"Последняя подтверждённая цена · {money(last.amount)}   —   {checked_at(last)}"
        )
        self.stats.set_text(
            f"Минимум {money(low)}   ·   Средняя {money(average)}   ·   Максимум {money(high)}\nПодтверждено: {count} из {len(samples)} проверок"
        )
        self.chart.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [self.info.get_text() + " " + self.stats.get_text()],
        )


def show(window, source, data, article, base, store=None):
    ProductDialog(source, data, article, base, store).present(window)
