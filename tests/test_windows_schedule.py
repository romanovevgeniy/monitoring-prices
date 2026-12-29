from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import windows_schedule as scheduler


class WindowsScheduleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.plan = dict(days=[0, 2, 6], start=555, end=675, interval=60, enabled=True, jobs=[
            dict(source=str(self.root / f"Телефоны {i}.xlsx"), links="", folder=str(self.root),
                 template="all", table="Смартфоны", keys=["mts"]) for i in range(2)
        ])
        for attr, value in (("DIRECTORY", self.root), ("register", None), ("check_book", None)):
            p = patch.object(scheduler, attr, value) if value else patch.object(scheduler, attr)
            setattr(self, attr, p.start())
            self.addCleanup(p.stop)

    def test_calendar(self):
        plan = dict(self.plan, id="a" * 32)
        app = r"C:\Мои программы & цены\MonitoringPrices.exe"
        xml = ET.fromstring(scheduler.task_xml(plan, app, "S-1-5-21-123"))
        triggers = xml.findall(".//{*}CalendarTrigger")
        self.assertEqual([e.findtext("{*}StartBoundary")[-8:] for e in triggers],
                         ["09:15:00", "10:15:00", "11:15:00"])
        for trigger in triggers:
            days = trigger.find(".//{*}DaysOfWeek")
            self.assertEqual([d.tag.split("}")[1] for d in days], ["Monday", "Wednesday", "Sunday"])
        self.assertEqual(xml.findtext(".//{*}Command"), app)
        self.assertEqual(xml.findtext(".//{*}Arguments"), "--scheduled " + plan["id"])
        self.assertEqual(xml.findtext(".//{*}LogonType"), "InteractiveToken")
        self.assertEqual(xml.findtext(".//{*}MultipleInstancesPolicy"), "IgnoreNew")

    def test_daily_and_invalid(self):
        self.assertEqual(scheduler.times(dict(self.plan, interval=0, start=1439)), [1439])
        for change in (dict(days=[]), dict(days=[7]), dict(end=570), dict(interval=7), dict(start=-1)):
            with self.assertRaises(ValueError):
                scheduler.times(dict(self.plan, **change))
        with self.assertRaises(ValueError):
            scheduler.run("../bad")
        with self.assertRaises(ValueError):
            scheduler.manage("save", dict(self.plan, jobs=[self.plan["jobs"][0]] * 2))
        self.register.assert_not_called()

    def test_edit_disable_delete_and_failed_registration(self):
        plan = scheduler.manage("save", self.plan)
        self.register.side_effect = RuntimeError("scheduler offline")
        with self.assertRaises(RuntimeError):
            scheduler.manage("save", dict(plan, days=[1]))
        self.assertEqual(scheduler.manage("list", {})[0]["days"], [0, 2, 6])
        self.register.side_effect = None
        scheduler.manage("save", dict(plan, enabled=False))
        with patch.object(scheduler, "collect") as collect:
            scheduler.run(plan["id"])
            collect.assert_not_called()
        scheduler.manage("delete", plan)
        self.assertEqual(scheduler.manage("list", {}), [])

    def test_concurrent_failure_isolation(self):
        plan = scheduler.manage("save", self.plan)
        barrier = threading.Barrier(2, timeout=3)

        def work(job):
            barrier.wait()
            if job == plan["jobs"][0]:
                raise OSError("missing file")
            return "ready"

        with patch.object(scheduler, "collect", work), self.assertRaises(RuntimeError):
            scheduler.run(plan["id"])
        last = scheduler.manage("list", {})[0]["last"]
        self.assertIn("missing file", last)
        self.assertIn("ready", last)
