"""Где лежат код и рабочие файлы.

Из исходников (Mac, папка проекта) всё в папке проекта.
В собранной программе (PyInstaller) код лежит внутри приложения, куда писать нельзя, поэтому профиль браузера,
links.xlsx по умолчанию и results/ — в %LOCALAPPDATA%\\Мониторинг цен (Windows)
или ~/Library/Application Support/Мониторинг цен (Mac), или
$XDG_DATA_HOME/monitoring-prices (Linux).
"""
import os
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)

# Код и ресурсы
APP_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))

# Рабочие файлы
if FROZEN and sys.platform == "darwin":
    DATA_DIR = Path.home() / "Library" / "Application Support" / "Мониторинг цен"
elif FROZEN and sys.platform == "linux":
    data_home = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data_home.is_absolute():
        data_home = Path.home() / ".local" / "share"
    DATA_DIR = data_home / "monitoring-prices"
elif FROZEN:
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Мониторинг цен"
else:
    DATA_DIR = Path(__file__).parent
DATA_DIR.mkdir(parents=True, exist_ok=True)

# MONITORING_PROFILE_DIR — другой профиль браузера (например, для проверки, пока идёт основной прогон)
PROFILE_DIR = Path(os.environ.get("MONITORING_PROFILE_DIR") or DATA_DIR / ".browser-profile")
RESULTS_DIR = DATA_DIR / "results"


def system_environment():
    """Вернуть исходный путь библиотек для внешних программ на Linux."""
    env = os.environ.copy()
    if FROZEN and sys.platform == "linux":
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = original
    return env
