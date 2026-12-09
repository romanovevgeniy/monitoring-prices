"""Проверка настоящих Qt-виджетов с временными настройками и файлами."""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
import openpyxl
import desktop_app


class DesktopTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_create_tv_links_before_monitoring(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            settings.setValue("rootDirectory", str(root))
            settings.setValue("template/ТВ", "all")
            source = root / "tv.xlsx"
            wb = openpyxl.Workbook()
            wb.active.append(["Артикул", "Мвидео", "DNS", "Ozon", "Wildberries", "НОСИМО"])
            wb.active.append([None])
            wb.active.append(["UE32H5000FUXRU"])
            wb.save(source)
            window = desktop_app.MainWindow(settings)
            try:
                window.set_source(source)
                self.assertTrue(window.open_links_btn.isEnabled())
                self.assertEqual(window.open_links_btn.text(), "Создать файл ссылок")
                window.open_links_btn.click()
                self.assertTrue(window.process.waitForFinished(15000))
                self.assertEqual(window.phase, "finished")
                links = root / "Ссылки" / "links_tv.xlsx"
                with patch.object(window, "open_workbook") as show:
                    window.open_links_btn.click()
                    show.assert_called_once_with(links, mode="links")
                workbook = openpyxl.load_workbook(links, read_only=True)
                try:
                    self.assertEqual(workbook["ТВ"]["A2"].value, "UE32H5000FUXRU")
                finally:
                    workbook.close()
            finally:
                window.close()

    def test_windows_keep_awake_toggles_during_price_run(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / "settings.ini"), QSettings.IniFormat)
            window = desktop_app.MainWindow(settings)
            self.addCleanup(window.close)
            win = Mock()
            with patch.object(desktop_app.sys, "platform", "win32"), patch("ctypes.windll", win, create=True):
                window.keep_awake.setChecked(True)
                win.kernel32.SetThreadExecutionState.assert_called_with(0x80000000)
                window.begin("running")
                win.kernel32.SetThreadExecutionState.assert_called_with(0x80000001)
                window.keep_awake.setChecked(False)
                win.kernel32.SetThreadExecutionState.assert_called_with(0x80000000)
                window.keep_awake.setChecked(True)
                win.kernel32.SetThreadExecutionState.assert_called_with(0x80000001)
                window.end("finished")
                win.kernel32.SetThreadExecutionState.assert_called_with(0x80000000)
            self.assertTrue(settings.value("keepAwake", type=bool))

    def test_switch_preserves_legacy_selection_and_phone_stores(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            settings = QSettings(str(root/'settings.ini'), QSettings.IniFormat)
            settings.setValue('rootDirectory', str(root/'results'))
            settings.setValue('stores/ТВ', ['dns'])
            (root/'results').mkdir()
            tv = root/'tv.xlsx'
            wb = openpyxl.Workbook();wb.active.append(['Артикул','Мвидео','DNS','Ozon','Wildberries','НОСИМО']);wb.save(tv)
            phone = root/'phone.xlsx'
            wb = openpyxl.Workbook();wb.active.append(['Артикул','Наименование','Мвидео','DNS','МТС','samsungstore','НОСИМО']);wb.save(phone)
            with patch.object(desktop_app, 'QSettings', return_value=settings):
                window = desktop_app.MainWindow()
            try:
                window.set_source(tv)
                self.assertEqual(window.active_template(), 'tv-spb')
                self.assertEqual(window.selected_stores(), ['samsungstore'])
                self.assertTrue(window.fill_btn.isHidden())
                window.template_picker.setCurrentIndex(window.template_picker.findData('all'))
                self.assertEqual(window.selected_stores(), ['dns'])
                self.assertEqual(set(window.store_checks), {'mvideo','dns','ozon','wb'})
                window.template_picker.setCurrentIndex(window.template_picker.findData('tv-spb'))
                self.assertEqual(window.selected_stores(), ['samsungstore'])
                window.set_source(phone)
                self.assertEqual(window.active_template(), 'all')
                self.assertEqual(set(window.store_checks), {'mvideo','dns','mts','samsungstore'})
            finally:
                window.close()
