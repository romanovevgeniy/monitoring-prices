from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path

from price_history import History, save_snapshot


class HistoryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "ТВ.xlsx"
        self.db = self.source.parent / "data" / "history.sqlite3"
        self.history = History(self.db, self.source, "ТВ", "all")

    def save(self, values, stores=("dns",), state="done"):
        jobs = {
            s: [("ТВ", i, a) for i, (a, store, _, _) in enumerate(values) if s == store]
            for s in stores
        }
        records = [
            dict(
                article=a,
                store=s,
                value=v,
                status=status,
                checkedAt="2026-01-01T09:00:00+07:00",
            )
            for a, s, v, status in values
        ]
        report = dict(
            source=str(self.source), table="ТВ", template="all", records=records
        )
        return save_snapshot(self.db, report, jobs, state)

    def test_snapshot_uses_same_resolved_source_as_history(self):
        self.source = self.source.parent / "nested" / ".." / self.source.name
        run = self.save([("A", "dns", 100, "ok")])
        self.assertEqual([row[0] for row in self.history.runs()], [run])

    def test_same_day_and_template_isolation(self):
        self.assertEqual(self.history.runs(), [])
        first = self.save([("A", "dns", 104.15, "ok"), ("A", "wb", 120, "ok")])
        second = self.save([("A", "dns", 99.10, "ok"), ("B", "dns", 100, "ok")])
        self.assertEqual([r[0] for r in self.history.runs()], [second, first])
        rows = self.history.compare(first, second)
        self.assertEqual(
            rows,
            [
                ("A", "dns", ("ok", 10415), ("ok", 9910), -505),
                ("B", "dns", ("absent", None), ("ok", 10000), None),
            ],
        )
        for path, kind, template in [
            (self.source, "ТВ", "tv-spb"),
            (self.source, "Смартфоны", "all"),
            ("other.xlsx", "ТВ", "all"),
        ]:
            h = History(self.db, path, kind, template)
            self.assertEqual(h.runs(), [])
            self.assertEqual(h.compare(first, second), [])

    def test_old_values_and_invalid_prices_are_not_deltas(self):
        bad = [
            ("A", "dns", 1, "error"),
            ("B", "dns", 1, "pending"),
            ("C", "dns", 1, "missing"),
            ("D", "dns", 0, "ok"),
            ("E", "dns", -2, "ok"),
            ("F", "dns", "-", "ok"),
        ]
        first = self.save([(a, s, 100, "ok") for a, s, *_ in bad])
        second = self.save(bad, state="stopped")
        self.assertEqual(self.history.runs()[0][-1], "stopped")
        rows = self.history.compare(first, second)
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(new[1] is None and d is None for _, _, _, new, d in rows))

    def test_store_changes_and_unchanged(self):
        first = self.save([("A", "dns", 10, "ok"), ("B", "dns", 15, "ok")])
        second = self.save(
            [("A", "dns", 10, "ok"), ("B", "dns", 20, "ok"), ("A", "wb", 50, "ok")],
            ("dns", "wb"),
        )
        self.assertEqual(
            [row[-1] for row in self.history.compare(first, second)], [0, None, 500]
        )

    def test_atomic_rollback(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.save([("A", "dns", 10, "ok")] * 2)
        self.assertEqual(self.history.runs(), [])

    def test_calendar_periods_and_gaps(self):
        from datetime import datetime, timedelta
        from price_history import statistics

        now = datetime.now().astimezone()
        for age, price, status in [
            (90, 110, "ok"),
            (30, 111, "ok"),
            (7, 112, "ok"),
            (6, 100, "ok"),
            (4, 50, "error"),
            (0, 100.01, "ok"),
        ]:
            run = self.save([("A", "dns", price, status), ("B", "dns", 999, "ok")])
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute(
                    "UPDATE runs SET finished=? WHERE id=?",
                    ((now - timedelta(days=age)).isoformat(), run),
                )
        samples = self.history.product("A", 7, now)["dns"]
        self.assertEqual([s.amount for s in samples], [10000, None, 10001])
        self.assertEqual(statistics(samples), (10000, 10001, 10001, 2))
        self.assertEqual(len(self.history.product("A", 30, now)["dns"]), 4)
        self.assertEqual(len(self.history.product("A", 90, now)["dns"]), 5)
        self.assertEqual(self.history.product("C", 7, now), {})
        self.assertIsNone(statistics(samples[1:2]))
        self.assertEqual(
            History(self.db, self.source, "ТВ", "tv-spb").product("A", 90), {}
        )

    def test_product_store_separation(self):
        from price_history import statistics

        self.save([("A", "dns", 25, "ok"), ("A", "wb", 10, "ok")], ("dns", "wb"))
        self.save([("A", "dns", 30, "ok"), ("A", "wb", 10, "missing")], ("dns", "wb"))
        series = self.history.product("A", 30)
        self.assertEqual(statistics(series["dns"]), (2500, 2750, 3000, 2))
        self.assertEqual(statistics(series["wb"]), (1000, 1000, 1000, 1))
        self.assertEqual(series["wb"][-1].status, "missing")

    def test_alerts_ignore_failed_checks_and_use_inclusive_threshold(self):
        first = self.save(
            [("A", "dns", 100, "ok"), ("B", "dns", 200, "ok"), ("C", "dns", 100, "ok")]
        )
        self.assertEqual(self.history.alerts(first, 5), [])
        self.save([("A", "dns", 40, "error"), ("B", "dns", 1, "pending")])
        last = self.save(
            [
                ("A", "dns", 95, "ok"),
                ("B", "dns", 220, "ok"),
                ("C", "dns", 104.99, "ok"),
                ("D", "dns", 120, "ok"),
            ]
        )
        self.assertEqual(
            self.history.alerts(last, 5),
            [("B", "dns", 2000, 20000), ("A", "dns", -500, 10000)],
        )
        self.assertEqual(
            History(self.db, self.source, "ТВ", "tv-spb").alerts(last, 5), []
        )
        stopped = self.save([("A", "dns", 150, "ok")], state="stopped")
        self.assertEqual(self.history.alerts(stopped, 5), [])
