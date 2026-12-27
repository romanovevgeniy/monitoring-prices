import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

if sys.platform.startswith("linux"):
    import gnome_schedule as schedule


@unittest.skipUnless(sys.platform.startswith("linux"), "requires Linux")
class ScheduleTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "monitoring-prices" / "gnome.json"
        self.directory = self.root / "systemd" / "user"
        self.source = str(self.root / "ТВ 100% $x.xlsx")
        self.records = {self.source: {"daily": "09:35"}}
        self.timer = self.directory / (
            "monitoring-prices-" + schedule.identity(self.source) + ".timer"
        )

    def test_enable_change_disable(self):
        with patch.object(schedule, "systemctl") as ctl:
            schedule.save_profiles(self.file, {}, self.records)
            self.assertIn("09:35:00", self.timer.read_text())
            self.assertNotIn(
                self.source, self.timer.with_suffix(".service").read_text()
            )
            ctl.assert_called_with("restart", self.timer.name)
            updated = {self.source: {"daily": "23:59"}}
            schedule.save_profiles(self.file, self.records, updated)
            self.assertIn("23:59:00", self.timer.read_text())
            schedule.save_profiles(self.file, updated, {})
            ctl.assert_any_call("disable", "--now", self.timer.name)
            self.assertFalse(self.timer.exists())
            self.assertFalse(self.timer.with_suffix(".service").exists())
            self.assertEqual(json.loads(self.file.read_text()), {})

    def test_manual_profile_does_not_need_bus(self):
        with patch.object(schedule, "systemctl") as ctl:
            schedule.save_profiles(self.file, {}, {self.source: {"daily": None}})
            ctl.assert_not_called()

    def test_failed_restart_rolls_back(self):
        with patch.object(schedule, "systemctl") as ctl:
            schedule.save_profiles(self.file, {}, self.records)
            before = self.timer.read_bytes()
            ctl.side_effect = [None, None, RuntimeError("bus"), None, None, None]
            with self.assertRaisesRegex(RuntimeError, "bus"):
                schedule.save_profiles(
                    self.file, self.records, {self.source: {"daily": "10:00"}}
                )
            self.assertEqual(before, self.timer.read_bytes())
            self.assertEqual(json.loads(self.file.read_text()), self.records)

    def test_invalid_times(self):
        for value in ("25:00", "11:61", "9:30", "08:30\n[Install]"):
            with self.assertRaises(ValueError):
                schedule.units(schedule.identity(self.source), value)

    def test_concurrent_jobs(self):
        profile = {"template": "tv-spb"}
        with (
            schedule.job_lock(self.root, self.source, profile),
            self.assertRaises(RuntimeError),
            schedule.job_lock(self.root, self.source, profile),
        ):
            self.fail("double lock")
        with schedule.job_lock(self.root, self.source, profile):
            pass

    @unittest.skipUnless(shutil.which("systemd-analyze"), "no systemd")
    def test_verify_timer(self):
        with patch.object(schedule, "systemctl"):
            schedule.save_profiles(self.file, {}, self.records)
        subprocess.run(
            [
                "systemd-analyze",
                "verify",
                "--man=no",
                self.timer,
                self.timer.with_suffix(".service"),
            ],
            capture_output=True,
            check=True,
        )
