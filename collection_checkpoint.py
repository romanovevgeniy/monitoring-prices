"""Recover confirmed checks after an interrupted GNOME job."""

import hashlib
import json
import tempfile
from datetime import date, datetime
from pathlib import Path

from stores import Result


class Checkpoint:
    def __init__(self, database, source, template, jobs, root):
        source = Path(source).resolve()
        folder = Path(database).parent / "in-progress"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = folder / (
            hashlib.sha256(str(source).encode()).hexdigest() + ".json"
        )
        inputs = [
            date.today().isoformat(),
            template,
            str(root),
            jobs,
            hashlib.sha256(source.read_bytes()).hexdigest(),
        ]
        self.signature = hashlib.sha256(
            json.dumps(inputs, sort_keys=True, default=str).encode()
        ).hexdigest()
        self.values = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if (
                    isinstance(data, dict)
                    and data.get("signature") == self.signature
                    and isinstance(data.get("values"), dict)
                ):
                    self.values = data["values"]
            except ValueError:
                pass
            if not self.values:
                self.clear()

    def save(self, store, row, result, stamp):
        self.values[f"{store}/{row}"] = [result.price, result.url, result.note, stamp]
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.path.parent, delete=False
        ) as f:
            temp = Path(f.name)
            try:
                json.dump(
                    {"signature": self.signature, "values": self.values},
                    f,
                    ensure_ascii=False,
                    allow_nan=False,
                )
                f.close()
                temp.replace(self.path)
            finally:
                temp.unlink(missing_ok=True)

    def read(self, store, row):
        item = self.values.get(f"{store}/{row}")
        if not isinstance(item, list) or len(item) != 4:
            return None
        price, url, note, stamp = item
        if price is not None and not (
            type(price) in (int, float) and 0 < price <= 1_000_000_000
        ):
            return None
        if not all(isinstance(x, str) for x in (url, note, stamp)):
            return None
        try:
            checked = datetime.fromisoformat(stamp)
            now = datetime.now().astimezone()
            if (
                checked.tzinfo is None
                or checked > now
                or checked.astimezone().date() != now.date()
            ):
                return None
        except (ValueError, OverflowError):
            return None
        return Result(price, url, note), stamp

    def clear(self):
        self.path.unlink(missing_ok=True)
