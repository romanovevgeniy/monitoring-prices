"""Local snapshots of actual monitoring jobs. Monetary values are integer kopecks."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import sqlite3

from history_backup import history_lock

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL, category TEXT NOT NULL, template TEXT NOT NULL,
    finished TEXT NOT NULL, state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_by_source ON runs(source, category, template, id);
CREATE TABLE IF NOT EXISTS prices (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    article TEXT NOT NULL, store TEXT NOT NULL, status TEXT NOT NULL,
    kopecks INTEGER, checked TEXT NOT NULL,
    PRIMARY KEY(run_id, article, store)
);
"""


def observation(record):
    status = record["status"]
    value = record.get("value")
    if status != "ok":
        return status, None
    if (
        type(value) in (int, float)
        and 0 < value <= 1_000_000_000
        and record.get("checkedAt")
    ):
        amount = int(
            (Decimal(str(value)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        )
        if amount:
            return "ok", amount
    return "unknown", None


def save_snapshot(database, report, jobs, state):
    category = report["table"]
    attempted = {
        (item[2], store)
        for store, items in jobs.items()
        for item in items
        if item[0] == category
    }
    records = [r for r in report["records"] if (r["article"], r["store"]) in attempted]
    if not records:
        return
    path = Path(database)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with history_lock(path), closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA)
        run = db.execute(
            "INSERT INTO runs(source,category,template,finished,state) VALUES(?,?,?,?,?)",
            (
                str(Path(report["source"]).resolve()),
                category,
                report["template"],
                datetime.now().astimezone().isoformat(timespec="seconds"),
                state,
            ),
        ).lastrowid
        db.executemany(
            "INSERT INTO prices VALUES(?,?,?,?,?,?)",
            (
                (run, r["article"], r["store"], *observation(r), r.get("checkedAt", ""))
                for r in records
            ),
        )
        return run


class History:
    def __init__(self, database, source, category, template):
        self.path = Path(database)
        self.key = (str(Path(source).resolve()), category, template)

    def query(self, sql, *params):
        with closing(
            sqlite3.connect(
                self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2
            )
        ) as db:
            return db.execute(sql, (*self.key, *params)).fetchall()

    def runs(self):
        if not self.path.exists():
            return []
        return self.query("""SELECT id,finished,state FROM runs
            WHERE source=? AND category=? AND template=? ORDER BY id DESC""")

    def compare(self, before, after):
        rows = self.query(
            """SELECT run_id,article,store,status,kopecks FROM runs
            JOIN prices ON id=run_id WHERE source=? AND category=? AND template=?
            AND id IN (?,?) ORDER BY article,store""",
            before,
            after,
        )
        pairs = {}
        for run, article, store, status, value in rows:
            pairs.setdefault((article, store), {})[run] = (status, value)
        result = []
        for (article, store), samples in pairs.items():
            old = samples.get(before, ("absent", None))
            new = samples.get(after, ("absent", None))
            delta = new[1] - old[1] if None not in (old[1], new[1]) else None
            result.append((article, store, old, new, delta))
        return result

    def alerts(self, run, threshold):
        """Compare a saved job with the last confirmed price for each pair."""
        if not 1 <= threshold <= 100:
            raise ValueError("Порог должен быть от 1 до 100 процентов.")
        rows = self.query(
            """
            SELECT p.article,p.store,p.kopecks,(
                SELECT old.kopecks FROM runs r JOIN prices old ON old.run_id=r.id
                WHERE r.source=current.source AND r.category=current.category
                  AND r.template=current.template AND r.id<current.id
                  AND old.article=p.article AND old.store=p.store
                  AND old.status='ok' AND old.kopecks>0
                ORDER BY r.id DESC LIMIT 1
            ) FROM runs current JOIN prices p ON p.run_id=current.id
            WHERE source=? AND category=? AND template=? AND current.id=?
              AND current.state='done' AND p.status='ok' AND p.kopecks>0
        """,
            run,
        )
        changes = [
            (a, s, new - old, old)
            for a, s, new, old in rows
            if old and abs(new - old) * 100 >= threshold * old
        ]
        return sorted(changes, key=lambda r: abs(r[2]) / r[3], reverse=True)

    def product(self, article, days, now=None):
        """Group observations by store, including failed checks as gaps."""
        if days not in (7, 30, 90):
            raise ValueError("Некорректный период истории")
        if not self.path.exists():
            return {}
        today = (now or datetime.now().astimezone()).astimezone().date()
        rows = self.query(
            """
            SELECT id,finished,store,status,kopecks,checked
            FROM runs JOIN prices ON run_id=id
            WHERE source=? AND category=? AND template=? AND article=?
              AND date(finished,'localtime') BETWEEN ? AND ?
            ORDER BY id
        """,
            article,
            (today - timedelta(days=days - 1)).isoformat(),
            today.isoformat(),
        )
        by_store = {}
        for number, finished, store, status, value, checked in rows:
            stamp = datetime.fromisoformat(finished).astimezone()
            confirmed = value if status == "ok" and value and value > 0 else None
            by_store.setdefault(store, []).append(
                Sample(number, stamp, status, confirmed, checked)
            )
        return by_store


@dataclass(frozen=True)
class Sample:
    run: int
    stamp: datetime
    status: str
    amount: int | None
    checked: str


def statistics(samples):
    amounts = [sample.amount for sample in samples if sample.amount is not None]
    if not amounts:
        return None
    count = len(amounts)
    return min(amounts), (2 * sum(amounts) + count) // (2 * count), max(amounts), count
