"""Register a source checkout in the current user's app menu."""

from pathlib import Path
import shutil
import subprocess
from gi.repository import GLib

root = Path(__file__).resolve().parents[2]
target = (
    Path(GLib.get_user_data_dir())
    / "applications/io.github.romanovevgeniy.MonitoringPrices.desktop"
)
target.parent.mkdir(parents=True, exist_ok=True)
entry = GLib.KeyFile()
script = str(root / "desktop_gnome.py").replace("%", "%%")
for char in ("\\", '"', "$", "`"):
    script = script.replace(char, "\\" + char)
for key, value in {
    "Type": "Application",
    "Name": "Мониторинг цен (GNOME)",
    "Exec": f'/usr/bin/python3 "{script}" %f',
    "Icon": str(root / "assets/gnome-monitoring.svg"),
    "MimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;",
    "Categories": "Office;",
    "X-GNOME-UsesNotifications": "true",
}.items():
    entry.set_string("Desktop Entry", key, value)
entry.save_to_file(str(target))
if shutil.which("update-desktop-database"):
    subprocess.run(["update-desktop-database", str(target.parent)], check=True)
print(target)
