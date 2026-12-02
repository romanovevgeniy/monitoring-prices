import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class LinuxPackagePathsTest(unittest.TestCase):
    def test_frozen_linux_uses_absolute_xdg_data_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            for value, expected in (
                (str(home / "custom"), home / "custom"),
                ("relative", home / ".local" / "share"),
                ("", home / ".local" / "share"),
            ):
                with self.subTest(xdg=value), patch.dict(os.environ, {"XDG_DATA_HOME": value}, clear=True), \
                        patch.object(Path, "home", return_value=home), \
                        patch.object(sys, "platform", "linux"), patch.object(sys, "frozen", True, create=True):
                    paths = runpy.run_path(str(Path(__file__).resolve().parents[1] / "paths.py"))
                    data = expected / "monitoring-prices"
                    self.assertEqual(paths["DATA_DIR"], data)
                    self.assertEqual(paths["PROFILE_DIR"], data / ".browser-profile")
                    self.assertEqual(paths["RESULTS_DIR"], data / "results")
