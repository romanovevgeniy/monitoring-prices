"""Check installed GTK and the frozen Excel worker without project dependencies."""

import shutil
import sys
import tempfile
import time
from pathlib import Path

lib = Path("/usr/lib/monitoring-prices")
sys.path.insert(0, str(lib))
from desktop_gnome import Adw, Gio, GLib, Window, workbook
from gnome_jobs import BOOKS, ENGINE
from gnome_files import request

assert ENGINE.is_file()
assert len(list(BOOKS.glob("*.xlsx"))) == 3
app = Adw.Application(
    application_id="io.github.romanovevgeniy.MonitoringPricesTest",
    flags=Gio.ApplicationFlags.NON_UNIQUE,
)
app.register()
window = Window(app)
window.present()
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "Телефоны.xlsx"
    shutil.copy(BOOKS / "Smartphones-and-Tablets.xlsx", path)
    window.load(path)
    deadline = time.monotonic() + 30
    while window.busy:
        assert time.monotonic() < deadline
        GLib.MainContext.default().iteration(False)
        time.sleep(0.002)
    assert window.data["count"] > 0
    links = Path(tmp) / "Ссылки.xlsx"
    request("create", source=str(path), destination=str(links))
    assert request("links", path=str(links), sheet="Смартфоны")["rows"]
    assert workbook(BOOKS / "TV-Samsungstore-SPB.xlsx")["template"] == "tv-spb"
    window.monitor.configure()
    assert window.get_visible_dialog()
window.close()
print("Installed GNOME window, bundled templates and frozen tools OK")
