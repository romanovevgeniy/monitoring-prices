"""Сбор цен по таблицам мониторинга.

Примеры:
    .venv/bin/python run.py                       # все таблицы из config, результат в results/
    .venv/bin/python run.py --tables ТВ --stores wb,ozon
    .venv/bin/python run.py --articles UE32H5000FUXRU,UE32F6000FUXRU
    .venv/bin/python run.py --file ~/Desktop/ТВ.xlsx --out ~/Мониторинг   # любой файл -> ~/Мониторинг/Мониторинг <дата>/
"""
import argparse
import asyncio
import csv
import json
import random
import signal
import sys
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path

import openpyxl
from playwright.async_api import async_playwright

from config import GALAXYSTORE_URL, LINKS_FILE, STORES, TABLES
from excel import as_number, article_rows, detect_table, write_table
from monitoring_templates import apply_template, TV_SPB
from samsung_tv import SamsungTV
from tv_report import write_report
from result_quality import retry_pairs, write_run_report, failure_message
import layout
from make_links_template import link_stores
from screenshot import screenshot
import stores as stores_mod
from stores import STORE_IMPL, Result, StoreError, make_http_client

from paths import DATA_DIR as ROOT, PROFILE_DIR, RESULTS_DIR  # noqa: E402  (рабочие файлы: проект или папка пользователя)
DELAY = {"http": (1, 2.5), "browser": (2, 5)}
MISSING_LINK = "__monitoring_missing_link__"
JSON_EVENTS = False  # --json: события прогресса строками "@@{...}" для приложения "Мониторинг цен"


class StopWatcher:
    """Остановка прогона: SIGINT/SIGTERM (Mac) или появление стоп-файла (Windows, где сигналов нет)."""

    def __init__(self, stop_file=None):
        self.stop_file = Path(stop_file) if stop_file else None
        self.flag = False
        try:
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, self.set)
        except (NotImplementedError, RuntimeError):
            pass  # Windows: только стоп-файл

    def set(self):
        self.flag = True

    @property
    def requested(self):
        return self.flag or bool(self.stop_file and self.stop_file.exists())

    async def watch(self, on_stop):
        """Фоновая задача: как только попросили остановиться — вызвать on_stop()."""
        while not self.requested:
            await asyncio.sleep(1)
        on_stop()


def emit(kind, **data):
    if JSON_EVENTS:
        print("@@" + json.dumps({"type": kind, **data}, ensure_ascii=False), flush=True)


def links_path(args, table_name):
    """Файл ссылок таблицы: --links; с основной папкой (--root) — «Ссылки/links_tv.xlsx» / «links_smart.xlsx»;
    иначе links.xlsx в папке проекта."""
    if args.links:
        return Path(args.links).expanduser()
    return layout.links_file(args.root, table_name, args.legacy_links) if args.root else ROOT / LINKS_FILE


def load_all_links(args, tables):
    links = {}
    for t in tables:
        if t.get("template") != TV_SPB:
            links.update(load_links(links_path(args, t["name"])))
    return links


def load_links(path):
    """{(лист, артикул): {магазин: ссылка или "-"}}. Колонки — по порядку из config (A артикул, B название, дальше магазины)."""
    if not path.exists():
        print(f"Файл ссылок не найден: {path} — М.Видео/DNS/МТС/samsungstore обновлены не будут")
        return {}
    wb = openpyxl.load_workbook(path, read_only=True)
    links = {}
    for t in TABLES:
        if t["name"] not in wb.sheetnames:
            continue
        stores = link_stores(t)
        for r in wb[t["name"]].iter_rows(min_row=2, values_only=True):
            if not r or not r[0]:
                continue
            cells = {}
            for store, v in zip(stores, r[2:]):
                v = str(v).strip() if v is not None else ""
                if v.startswith("http") or v == "-":
                    cells[store] = v
            links[(t["name"], str(r[0]).strip())] = cells
    return links


def selected_tables(args):
    """Таблицы прогона: выбранный файл (тип определяется по заголовкам) или таблицы из config."""
    if args.file:
        t = detect_table(Path(args.file).expanduser().resolve())
        if not t:
            sys.exit(f"Не удалось определить тип таблицы по заголовкам: {args.file}")
        return [apply_template(t, getattr(args, "template", "all"))]
    # колонки — по заголовкам файла (detect_table), а не по буквам из config
    template = getattr(args, "template", "all")
    return [apply_template(detect_table(ROOT / t["file"]) or dict(t, file=str(ROOT / t["file"])), template)
            for t in TABLES if (not args.tables or t["name"] in args.tables)
            and (template != TV_SPB or t["name"] == "ТВ")]


def output_dir(args):
    """--root: папка дня в основной папке; --out: <папка>/Мониторинг <дата>/; без них — results/ в проекте."""
    if args.root:
        return layout.day_dir(args.root)
    return Path(args.out).expanduser() / f"Мониторинг {date.today().isoformat()}" if args.out else RESULTS_DIR


def build_jobs(args, links, tables):
    """Задания: магазин -> [(таблица, строка, артикул, url, ориентир_цены, модель)]."""
    jobs, missing = {}, []
    retry_book=getattr(args,'retry_report',None)
    pairs=None
    if retry_book:
        if not args.file or len(tables)!=1 or args.articles or args.limit:
            raise ValueError('Повтор требует одну исходную таблицу без дополнительных фильтров артикулов.')
        pairs=retry_pairs(retry_book,args.file,getattr(args,'template','all'))
        t=tables[0]
        book=openpyxl.load_workbook(t['file'],read_only=True)
        try: articles=set(article_rows(book.active,t))
        finally: book.close()
        if any(name!=t['name'] or article not in articles or store not in t['price_cols'] for name,article,store in pairs):
            raise ValueError('В отчёте повтора неизвестный артикул или магазин. Запустите новый сбор.')
    for t in tables:
        ws = openpyxl.load_workbook(t["file"]).active
        article_rows(ws, t)
        base_col = t["base_col"]
        n = 0
        for row in range(t["first_row"], ws.max_row + 1):
            article = ws[f"{t['article_col']}{row}"].value
            if not article or not str(article).strip():
                continue
            article = str(article).strip()
            if args.articles and article not in args.articles:
                continue
            n += 1
            if args.limit and n > args.limit:
                break
            row_links = links.get((t["name"], article), {})
            model = str(ws[f"{t['name_col']}{row}"].value or "").strip() if t.get("name_col") else None
            base_old = as_number(ws[f"{base_col}{row}"].value)
            for store, col in t["price_cols"].items():
                if args.stores and store not in args.stores:
                    continue
                if pairs is not None and (t['name'],article,store) not in pairs:
                    continue
                _, _, mode = STORE_IMPL[store]
                url = row_links.get(store)
                if mode == "auto":
                    url = GALAXYSTORE_URL.format(article.replace("/", "-"))
                if t.get("template") == TV_SPB:
                    mode, url = "search", None
                if mode == "link" and not url:
                    missing.append(f"{t['name']}: {article} — {STORES[store]}")
                    url = MISSING_LINK  # фиксируем непроверенную пару, цену не трогаем
                ref = None if t.get("template") == TV_SPB else as_number(ws[f"{col}{row}"].value) or base_old
                jobs.setdefault(store, []).append((t["name"], row, article, url, ref, model))
    if missing:
        print(f"Нет ссылки в файле ссылок ({len(missing)}) — эти ячейки не обновятся:")
        print("  " + "\n  ".join(missing))
        print("  Новые артикулы добавляются в файл ссылок командой: .venv/bin/python make_links_template.py")
        emit("missing_links", items=missing)
    return jobs


class Progress:
    """Общий прогресс по всем магазинам: процент, сделано/всего, оценка оставшегося времени.
    Дублируется в заголовок окна Терминала (видно и в свёрнутом окне)."""

    def __init__(self, store_totals):
        self.store_totals = store_totals
        self.total, self.done, self.start, self.eta_sec = sum(store_totals.values()), 0, time.time(), 0
        self.by_store = {}
        try:
            self.tty = open("/dev/tty", "w")
        except OSError:
            self.tty = None

    def tick(self, store, status):
        self.done += 1
        self.by_store.setdefault(store, Counter())[status] += 1
        pct = self.done * 100 // self.total
        # Магазины идут параллельно с разной скоростью — ждать придётся самый медленный
        elapsed = time.time() - self.start
        left = max(elapsed / sum(c.values()) * (self.store_totals[st] - sum(c.values()))
                   for st, c in self.by_store.items())
        self.eta_sec = int(left)
        eta = f"~{int(left // 60)} мин" if left >= 60 else "<1 мин"
        eta = "готово" if self.done == self.total else f"осталось {eta}"
        bar = "█" * (pct // 5) + "░" * (20 - pct // 5)
        if self.tty:
            self.tty.write(f"\033]0;Мониторинг {pct}% · {eta}\007")
            self.tty.flush()
        return f"{bar} {pct:>3}% {self.done}/{self.total} {eta:<17}"

    def retried(self, store, status):
        """Повтор прошёл: ошибка превращается в найденную цену / «нет»."""
        c = self.by_store[store]
        c["ошибка"] -= 1
        c[status] += 1

    def line(self):
        pct = self.done * 100 // self.total
        return f"{'█' * (pct // 5) + '░' * (20 - pct // 5)} {pct:>3}% {self.done}/{self.total} {'повтор':<17}"

    def summary(self):
        lines = ["Итого по магазинам:"]
        for store, c in self.by_store.items():
            lines.append(f"  {STORES[store]:<24} цен: {c['ok']:>3}   нет в наличии: {c['нет']:>3}   ошибок: {c['ошибка']:>3}   не проверено: {c['пропущено']:>3}")
        return "\n".join(lines)


# Повторный проход в конце: ошибки, которые могут пройти со второго раза (антибот, таймаут, сайт не ответил).
# «Ссылка на другой товар», «обновите ссылки» и т.п. повтор не исправит.
RETRY_ROUNDS = 2
RETRY_PAUSE = 30
NO_RETRY = ("другой товар", "обновите ссылки", "не нашёл id", "проверьте вручную")


def retryable(res):
    return not any(m in res.note for m in NO_RETRY)


async def fetch(func, target, url, article, ref, model):
    try:
        return await func(target, url=url, article=article, ref_price=ref, model=model)
    except StoreError as e:
        if "другой товар" in str(e):
            raise
        await asyncio.sleep(15)  # одна повторная попытка: таймауты и антибот обычно проходят
    except Exception:
        await asyncio.sleep(15)
    return await func(target, url=url, article=article, ref_price=ref, model=model)


async def run_store(store, items, page, http, results, log, progress, override=None, display_name=None, outcomes=None, checkpoint=None, pacing=None):
    display_name = display_name or STORES[store]
    func, needs_browser, _ = STORE_IMPL[store]
    lo, hi = DELAY["browser" if needs_browser else "http"]
    target = page if needs_browser else http
    if override:
        func = override
    failed = []

    def report(item, res, status, retry=False, restored_at=None):
        nonlocal checkpoint
        tname, row, article, *_ = item
        stamp = restored_at or datetime.now().astimezone().isoformat(timespec="seconds")
        if checkpoint and not restored_at and status in ("ok", "нет"):
            try:
                checkpoint.save(store, row, res, stamp)
            except (OSError, ValueError) as error:
                checkpoint = None
                emit("notice", message=f"Не удалось сохранить промежуточные цены. {error}")
        if outcomes is not None:
            outcomes[tname,article,store]=dict(status={'ok':'ok','нет':'missing','ошибка':'error','пропущено':'pending'}[status],
                note=res.note,checkedAt=stamp,url=res.url)
        if retry:
            progress.retried(store, status)
        line = progress.line() if retry else progress.tick(store, status)
        price = res.price if res.price is not None else "-"
        mark = " (восстановлено)" if restored_at else " (повтор)" if retry else ""
        print(f"{line} [{display_name:<24}] {article:<22} {status:<6} {price} {res.note}{mark}", flush=True)
        emit("item", store=display_name, table=tname, article=article, status=status, price=res.price, note=res.note,
             url=res.url, done=progress.done, total=progress.total, eta=progress.eta_sec, retry=retry)
        log.append([datetime.now().strftime("%H:%M:%S"), tname, article, display_name, status, price, res.url,
                    res.note + mark])

    async def attempt(item):
        tname, row, article, url, ref, model = item
        try:
            if pacing:
                from collection_slots import pace_store
                await pace_store(pacing, store, lo)
            res = await fetch(func, target, url, article, ref, model)
            results.setdefault(tname, {})[(row, store)] = res
            return res, "ok" if res.price is not None else "нет"
        except Exception as e:  # любая ошибка магазина не должна ронять весь прогон
            return Result(None, url or "", f"{type(e).__name__}: {e}"), "ошибка"

    for item in items:
        tname, row, article, url, ref, model = item
        cached = checkpoint.read(store, row) if checkpoint else None
        if cached:
            res, stamp = cached
            results.setdefault(tname, {})[(row, store)] = res
            report(item, res, "ok" if res.price is not None else "нет", restored_at=stamp)
            continue
        if url == MISSING_LINK:
            report(item,Result(None,'','Нет ссылки на товар. Заполните файл ссылок и запустите сбор.'),'пропущено')
            continue
        if url == "-":  # в links.xlsx отмечено, что товара в магазине нет
            res = Result(None, "", "нет в магазине (по links.xlsx)")
            results.setdefault(tname, {})[(row, store)] = res
            report(item, res, "нет")
            continue
        res, status = await attempt(item)
        report(item, res, status)
        if status == "ошибка" and retryable(res):
            failed.append(item)
        await asyncio.sleep(random.uniform(lo, hi))

    # Артикулы закончились — ещё раз по ошибкам: антибот к этому времени обычно отпускает
    for n in range(1, RETRY_ROUNDS + 1):
        if not failed:
            break
        print(f"\n{display_name}: повторяю ошибки ({len(failed)}), круг {n} из {RETRY_ROUNDS}", flush=True)
        emit("retry_round", store=display_name, count=len(failed), round=n, rounds=RETRY_ROUNDS)
        await asyncio.sleep(RETRY_PAUSE)
        still = []
        for item in failed:
            res, status = await attempt(item)
            if status == "ошибка":
                if retryable(res):
                    still.append(item)
                if outcomes is not None:
                    outcomes[item[0],item[2],store]=dict(status='error',note=res.note,
                        checkedAt=datetime.now().astimezone().isoformat(timespec='seconds'),url=res.url)
            else:
                report(item, res, status, retry=True)
            await asyncio.sleep(random.uniform(lo, hi))
        failed = still


def antibot_hook(watching):
    """Заглушка антибота на странице: окно Chrome — вперёд, сообщение в терминал и приложению."""
    async def hook(page, site, active):
        watching[site] = active
        if active:
            print(f"\n⚠ Антибот на {site}: откройте окно Chrome и пройдите проверку, если она не проходит сама\n",
                  flush=True)
            await bring_to_front(page)
        emit("antibot", site=site, active=active)
    return hook


async def bring_to_front(page):
    try:
        await page.bring_to_front()
        # Свернуть и развернуть — так окно выходит поверх остальных и на Mac, и на Windows
        cdp = await page.context.new_cdp_session(page)
        win = (await cdp.send("Browser.getWindowForTarget"))["windowId"]
        for state in ("minimized", "normal"):
            await cdp.send("Browser.setWindowBounds", {"windowId": win, "bounds": {"windowState": state}})
            await asyncio.sleep(0.3)
        await cdp.detach()
    except Exception:
        pass


def report_file(root, table):
    src = Path(table["file"])
    name = f"{src.stem} — samsungstore СПБ.xlsx" if table.get("template") == TV_SPB else src.name
    return layout.table_dir(root, table["name"]) / name


async def main(args):
    from collection_slots import collection_slot

    tables = selected_tables(args)
    if not args.root or not args.file:
        return await collect_tables(args, tables)
    table = tables[0]
    dst = report_file(args.root, table)
    resources = [args.file, dst]
    if table.get("template") != TV_SPB:
        resources.append(args.links or Path(args.root) / layout.LINKS_DIR / layout.LINKS_NAMES[table["name"]])
    with collection_slot(ROOT / ".collection-locks", resources) as slot:
        await collect_tables(args, tables, slot, dst)


async def collect_tables(args, tables, slot=0, destination=None):
    browser_profile = PROFILE_DIR.with_name(PROFILE_DIR.name + "-2") if slot else PROFILE_DIR
    spb = any(t.get("template") == TV_SPB for t in tables)
    labels = dict(STORES)
    if spb:
        labels["samsungstore"] = "samsungstore · Санкт-Петербург"
        if args.stores and set(args.stores) - {"samsungstore"}:
            raise ValueError("Для шаблона СПБ доступен только samsungstore")
        print("Шаблон: samsungstore · Санкт-Петербург. Сравнение с НОСИМО.")
    stores_mod.ANTIBOT_HOOK = antibot_hook({})
    if not await refresh_mvideo_links(args, tables, browser_profile):
        return
    links = load_all_links(args, tables)
    jobs = build_jobs(args, links, tables)
    if not jobs and spb:
        message = "Нечего обрабатывать: проверьте артикулы и фильтры выбранной таблицы ТВ"
        print(message)
        emit("nothing", message=message)
        return
    if not jobs:
        files = ", ".join(str(links_path(args, t["name"])) for t in tables)
        print("Нечего обрабатывать: проверьте фильтры и ссылки в", files)
        emit("nothing", links=files)
        return
    for store, items in jobs.items():
        print(f"{labels[store]}: {len(items)} позиций")
    active_tables={item[0] for items in jobs.values() for item in items}
    results, log = {name:{} for name in active_tables}, []
    outcomes_by_item = {}
    progress = Progress({k: len(v) for k, v in jobs.items()})
    print(f"Всего: {progress.total} проверок\n")
    emit("plan", total=progress.total, stores=[{"name": labels[k], "total": len(v)} for k, v in jobs.items()])
    checkpoint = None
    if getattr(args, "history_db", None) and args.file and not getattr(args, "retry_report", None):
        from collection_checkpoint import Checkpoint
        try:
            checkpoint = Checkpoint(args.history_db, args.file, args.template, jobs, args.root)
            recovered = sum(bool(checkpoint.read(key, item[1])) for key, items in jobs.items() for item in items)
            if recovered:
                emit("resumed", count=recovered)
        except OSError as error:
            emit("notice", message=f"Промежуточное сохранение недоступно. {error}")
    need_browser = any(STORE_IMPL[s][1] and any(
        item[3] != MISSING_LINK and not (checkpoint and checkpoint.read(s, item[1]))
        for item in items) for s, items in jobs.items())
    async with make_http_client() as http, async_playwright() as pw:
        ctx = None
        if need_browser:
            # Видимое окно: в headless-режиме Wildberries и Ozon не пропускают антибот
            ctx = await pw.chromium.launch_persistent_context(
                str(browser_profile), channel="chrome", headless=False, locale="ru-RU",
                viewport={"width": 1400, "height": 900},
                args=["--disable-blink-features=AutomationControlled"])
        tasks = []
        site = SamsungTV(http) if spb else None

        async def fetch_spb(_target, article, **_):
            return await site.find(article)

        for store, items in jobs.items():
            page = await ctx.new_page() if ctx and STORE_IMPL[store][1] else None
            tasks.append(asyncio.create_task(run_store(store, items, page, http, results, log, progress,
                                                            override=fetch_spb if spb else None,
                                                            display_name=labels[store],outcomes=outcomes_by_item,checkpoint=checkpoint,
                                                            pacing=ROOT / ".collection-locks" if destination else None)))
        stopped = False

        def stop():
            nonlocal stopped
            stopped = True
            for task in tasks:
                task.cancel()

        watcher = asyncio.create_task(StopWatcher(args.stop_file).watch(stop))
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        task_errors = [str(value) for value in outcomes if isinstance(value, Exception)]
        for error in task_errors:
            print(f"Авария задачи магазина: {error}", flush=True)
        watcher.cancel()
        if stopped:
            print(f"\nОстановлено пользователем: обработано {progress.done} из {progress.total}, собранное сохраняется")
            emit("stopped", done=progress.done, total=progress.total)
        if ctx:
            try:
                await ctx.close()
            except Exception:
                pass

    out = output_dir(args)
    out.mkdir(parents=True, exist_ok=True)
    stamp = date.today().isoformat()
    for t in tables:
        if t["name"] not in results:
            continue
        src = Path(t["file"])
        # Основная папка: <день>/ТВ/<исходник>; --out: <папка с датой>/<исходник>; results/ — с датой в имени
        if args.root:
            dst = destination or report_file(args.root, t)
            dst.parent.mkdir(parents=True, exist_ok=True)
        else:
            dst = out / (f"{src.stem} — samsungstore СПБ_{stamp}.xlsx" if spb else
                         (src.name if args.out else f"{src.stem}_{stamp}{src.suffix}"))
        # Повторный запуск в тот же день дописывает в уже собранный файл (например, перепроверка отдельных магазинов)
        changed = (write_report(t, src, dst, results[t["name"]], previous_source=getattr(args,"retry_report",None)) if spb else
                   write_table(t, dst if dst.exists() else (getattr(args,"retry_report",None) or src), dst, results[t["name"]], base_src_path=src))
        print(f"Сохранено: {dst}  (изменено ячеек: {changed})")
        if checkpoint:
            try:
                checkpoint.clear()
            except OSError as error:
                emit("notice", message=f"Не удалось удалить промежуточные цены. {error}")
        try:
            report = write_run_report(t,src,dst,jobs,outcomes_by_item,previous_source=getattr(args,'retry_report',None))
        except Exception as error:
            # Старые метаданные не должны подтверждать новый файл, если их запись сорвалась.
            from result_quality import report_path
            report_path(dst).unlink(missing_ok=True)
            emit('notice',message='Таблица сохранена, но актуальность цен не подтверждена: '+str(error))
        else:
            if getattr(args, "history_db", None):
                try:
                    from price_history import save_snapshot
                    state = "stopped" if stopped else "partial" if task_errors else "done"
                    snapshot = save_snapshot(args.history_db, report, jobs, state)
                    if snapshot:
                        emit("history", run=snapshot)
                        try:
                            from history_backup import backup
                            backup(args.history_db)
                        except Exception as error:
                            emit("notice", message="История записана, но резервная копия не обновлена. " + str(error))
                except Exception as error:
                    emit("notice", message="Excel сохранён, но запись истории не удалась. " + str(error))
        emit("saved", table=t["name"], path=str(dst), changed=changed)
        png = layout.screenshot_path(args.root, t["name"]) if args.root else out / "Скриншоты" / f"{dst.stem}.png"
        if args.root and spb:
            png = png.with_name("ТВ — samsungstore СПБ.png")
        separate = destination if slot or getattr(args, "parallel", False) else None
        if separate:
            png = png.parent / t["name"] / dst.with_suffix(".png").name
        if args.root and not spb:
            layout.snapshot_links(args.root, t["name"], args.links, report=separate)
        try:
            await screenshot(dst, png)
            print(f"Скриншот: {png}")
            emit("screenshot", table=t["name"], path=str(png))
        except Exception as e:  # скриншот — дополнение, без него результат всё равно сохранён
            print(f"Скриншот не получился: {e}")
    log_dir = layout.logs_dir(args.root) if args.root else out
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"Лог {datetime.now():%Y-%m-%d %H-%M-%S-%f}.csv"
    with open(log_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["время", "таблица", "артикул", "магазин", "статус", "цена", "ссылка", "примечание"])
        w.writerows(log)
    print("\n" + progress.summary())
    errors = sum(c["ошибка"] for c in progress.by_store.values())
    print(f"Лог: {log_path}  (ошибок: {errors}; в ячейках с ошибкой оставлены старые значения)")
    network_errors = sum(
        record["status"] == "error" and failure_message(record["note"])["code"] in ("network", "timeout", "offline", "resolution")
        for record in outcomes_by_item.values()
    )
    emit("summary", errors=errors, log=str(log_path),network_errors=network_errors,
         stores={labels[k]: dict(v) for k, v in progress.by_store.items()})
    if task_errors:
        raise RuntimeError("Сбор завершён не полностью: " + "; ".join(task_errors))


MVIDEO_REFRESH_LABEL = "М.Видео: обновление ссылок"


async def refresh_mvideo_links(args, tables, browser_profile=PROFILE_DIR):
    """Смартфоны: перед сбором цен заново выбираем ссылки М.Видео — у продавцов маркетплейса самое дешёвое
    предложение меняется каждый день (распродано, другой продавец). False — пользователь остановил прогон."""
    phone_tables = [t for t in tables if t.get("autofill") == "phones" and "mvideo" in t["price_cols"]]
    if (getattr(args,"retry_report",None) or args.no_links_refresh or args.articles or args.limit or not phone_tables
            or (args.stores and "mvideo" not in args.stores)):
        return True
    import fill_links  # здесь, а не наверху: fill_links сам импортирует run

    def forward(kind, **data):  # прогресс автозаполнения — отдельной строкой; его итоги («saved» и др.) не нужны
        if kind == "plan":
            emit(kind, total=data["total"], stores=[{"name": MVIDEO_REFRESH_LABEL, "total": data["total"]}])
        elif kind == "item":
            emit(kind, **dict(data, store=MVIDEO_REFRESH_LABEL))

    watcher = StopWatcher(args.stop_file)
    fill_links.run.emit, fill_links.run.StopWatcher = forward, lambda _stop_file: watcher
    for t in phone_tables:
        print(f"Обновляю ссылки М.Видео: {Path(t['file']).name}")
        try:
            await fill_links.fill(argparse.Namespace(
                browser_profile=browser_profile, file=t["file"], links=str(links_path(args, t["name"])), stores="mvideo",
                only_empty=False, only_missing=False, json=False, stop_file=args.stop_file))
        except Exception as e:  # не получилось — собираем цены по прежним ссылкам
            print(f"Ссылки М.Видео не обновлены ({type(e).__name__}: {e}) — цены по прежним ссылкам")
        if watcher.requested:
            print("Остановлено пользователем во время обновления ссылок")
            emit("stopped", done=0, total=0)
            return False
    return True


def parse_args():
    p = argparse.ArgumentParser(description="Мониторинг цен")
    p.add_argument("--template", choices=["all", TV_SPB], default="all",
                   help="all — прежние магазины; tv-spb — samsungstore Санкт-Петербург (ТВ)")
    p.add_argument("--tables", type=lambda s: s.split(","), help="ТВ,Смартфоны")
    p.add_argument("--file", help="таблица мониторинга (любой путь); тип определяется по заголовкам")
    p.add_argument("--out", help="папка для результатов; внутри создаётся «Мониторинг <дата>»")
    p.add_argument("--root", help="основная папка: ссылки в «Ссылки», результаты в папке дня (ТВ, Смартфоны, Скриншоты, Логи)")
    p.add_argument("--legacy-links", help="с --root: прежний файл ссылок — переносится в «Ссылки», если там ещё пусто")
    p.add_argument("--links", help=f"файл ссылок (по умолчанию: с --root — «Ссылки/links_tv|links_smart.xlsx», иначе {LINKS_FILE} в папке проекта)")
    p.add_argument("--detect", metavar="FILE", help="только определить тип таблицы и выйти")
    p.add_argument("--stores", type=lambda s: s.split(","), help=",".join(STORES))
    p.add_argument("--articles", type=lambda s: [a.strip() for a in s.split(",")])
    p.add_argument("--limit", type=int, help="не больше N артикулов из каждой таблицы")
    p.add_argument("--retry-report", help="xlsx результата: повторить только ошибочные пары товар–магазин")
    p.add_argument("--no-links-refresh", action="store_true",
                   help="смартфоны: не обновлять ссылки М.Видео перед сбором цен")
    p.add_argument("--json", action="store_true", help="события прогресса для приложения")
    p.add_argument("--parallel", action="store_true", help="Разделять снимки и копии ссылок по книгам")
    p.add_argument("--history-db", help="Локальная база SQLite для сравнения запусков")
    p.add_argument("--stop-file", help="если файл появится — остановиться и сохранить собранное")
    a = p.parse_args()
    unknown = set(a.stores or []) - set(STORES)
    if unknown:
        sys.exit(f"Неизвестные магазины: {unknown}. Доступны: {', '.join(STORES)}")
    return a


if __name__ == "__main__":
    args = parse_args()
    if args.detect:
        t = detect_table(Path(args.detect).expanduser())
        if t:
            t = apply_template(t, args.template)
        stores = [{"key": k, "name": "samsungstore · Санкт-Петербург" if t.get("template") == TV_SPB else STORES[k]}
                  for k in t["price_cols"]] if t else []
        print(json.dumps({"table": t and t["name"], "stores": stores}, ensure_ascii=False))
        sys.exit(0 if t else 1)
    JSON_EVENTS = args.json
    try:
        asyncio.run(main(args))
    except Exception as error:
        info=failure_message(error)
        emit('failure',**info)
        print(info['message']+' '+info['action'],file=sys.stderr)
        print(str(error),file=sys.stderr)
        sys.exit(1)
