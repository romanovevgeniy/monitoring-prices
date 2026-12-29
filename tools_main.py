"""Единая точка входа скриптов для собранной программы (PyInstaller): `monitoring-tools <скрипт> [аргументы]`.

Mac-приложение (SwiftUI) и Windows-приложение (WinUI 3) вызывают её вместо `python <скрипт>.py`,
когда скрипты встроены в программу.
"""
import runpy
import sys

TOOLS = {"schedule": "windows_schedule", "books": "gnome_books", "run": "run", "fill_links": "fill_links", "nosimo": "nosimo", "make_links": "make_links_template", "preview": "workbook_preview"}

if __name__ == "__main__":
    # Вывод всегда в UTF-8 (приложения читают его так): в консоли Windows по умолчанию cp1252/cp866,
    # и кириллица в print/--help роняет программу с UnicodeEncodeError
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) < 2 or sys.argv[1] not in TOOLS:
        sys.exit(f"Использование: monitoring-tools {{{'|'.join(TOOLS)}}} [аргументы]")
    module = TOOLS[sys.argv[1]]
    sys.argv = [module] + sys.argv[2:]
    runpy.run_module(module, run_name="__main__")
