"""Helper availability as observed by the hub, including gaps in observation."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from rookery import node_history as history
from rookery.hub import Hub


class NodeHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "hub.db"
        self.start = 1_800_000_000
        clock = patch("rookery.hub.time.time", return_value=self.start)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.hub = Hub(self.path)
        self.addCleanup(lambda: self.hub.close())

    def at(self, offset):
        self.clock.return_value = self.start + offset

    def beat(self, node="alpha", **data):
        return self.hub.call(node, "publish", {"sessions": [], **data})

    def summary(self, node="alpha"):
        with self.hub._tx(write=False) as db:
            rows = history.summaries(db, self.clock.return_value, node)
            return rows[0] if rows else None

    def events(self):
        with self.hub._tx(write=False) as db:
            return [(row[0] - self.start, *row[1:]) for row in db.execute(
                "SELECT at,state,reason FROM node_events WHERE node='alpha' ORDER BY at,rowid")]

    def details(self):
        with self.hub._tx(write=False) as db:
            return history.history(db, "alpha", self.clock.return_value)

    def test_legacy_and_no_session_helpers_staleness_and_reconnect(self):
        self.assertIsNone(self.summary())
        self.hub.call("alpha", "goodbye")
        self.assertIsNone(self.summary())
        self.beat(helper_version="0.4.7", platform="Linux")
        first = self.summary()
        self.assertTrue(first["connected"])
        self.assertEqual(first["first_heartbeat"], self.start)
        self.assertEqual((first["helper_version"], first["platform"]), ("0.4.7", "Linux"))
        self.assertIsNone(first["uptime_7d"])
        self.at(20)
        self.beat()  # old helper, optional fields absent
        self.assertEqual(self.events(), [(0, "up", None)])
        self.assertIsNone(self.summary()["helper_version"])
        self.at(80)
        self.assertTrue(self.summary()["connected"])
        self.at(90)
        stale = self.summary()  # read-only viewer before maintenance
        self.assertFalse(stale["connected"])
        self.assertEqual((stale["state_since"], stale["reason"]), (self.start + 80, "lost"))
        self.hub.maintain()
        self.hub.maintain()
        self.at(100)
        self.beat()
        self.assertEqual(self.events(), [(0, "up", None), (80, "down", "lost"), (100, "up", None)])
        self.assertEqual(self.summary()["uptime_30d"], 80)
        self.assertEqual(self.details()["windows"]["7d"]["unknown_seconds"], 7*history.DAY - 100)

    def test_reconnect_after_deadline_between_fleet_scans(self):
        self.beat()
        self.at(59)
        self.hub.maintain()
        self.at(62)
        self.beat()
        self.assertEqual(self.events(), [(0, "up", None), (60, "down", "lost"), (62, "up", None)])

    def test_clean_stop_immediately_invalidates_live_sessions_and_is_excluded(self):
        sid = "00000000-0000-4000-8000-000000000001"
        self.hub.call("alpha", "publish", {"sessions": [{"id": sid, "provider": "codex", "status": "idle"}]})
        self.at(5)
        self.hub.call("alpha", "goodbye")
        self.hub.call("alpha", "goodbye")
        self.assertFalse(self.hub.call("alpha", "list")["sessions"][0]["online"])
        self.assertEqual(self.summary()["reason"], "stopped")
        self.at(100)
        self.hub.maintain()
        self.beat()
        window = self.details()["windows"]["7d"]
        self.assertEqual((window["uptime_pct"], window["stopped_seconds"], window["lost_seconds"]), (100, 95, 0))
        self.assertEqual(self.events(), [(0, "up", None), (5, "down", "stopped"), (100, "up", None)])

    def test_resume_places_durations_on_hub_clock_despite_helper_skew(self):
        self.beat()
        self.at(70)
        self.hub.maintain()  # lost at 60, before the helper supplied evidence
        self.at(120)
        helper_start = self.start + 50 - 300
        helper_end = self.start + 110 - 300
        self.beat(slept_seconds=helper_end - helper_start, awake_seconds_since_wake=10)
        self.at(121)
        self.beat(slept_seconds=60, awake_seconds_since_wake=11)
        self.assertEqual(self.events(), [(0, "up", None), (50, "down", "asleep"),
                                        (110, "down", "lost"), (120, "up", None)])
        result = self.details()["windows"]["30d"]
        self.assertEqual(result["up_seconds"], 51)
        self.assertEqual(result["lost_seconds"], 10)
        self.assertEqual(result["asleep_seconds"], 60)
        self.assertAlmostEqual(result["uptime_pct"], 100*51/61)

    def test_restart_excludes_hub_gap_and_allows_full_recovery_window(self):
        self.beat()
        self.at(30)
        self.hub.close()
        self.at(500)
        self.hub = Hub(self.path)
        self.assertFalse(self.summary()["connected"])
        self.assertEqual(self.summary()["reason"], "unknown")
        self.at(515)
        self.beat()
        self.at(525)
        details = self.details()
        window = details["windows"]["7d"]
        self.assertEqual(window["lost_seconds"], 0)
        self.assertEqual(window["up_seconds"], 40)
        self.assertEqual(window["uptime_pct"], 100)
        self.assertTrue(any(seg["reason"] == "hub_down" and seg["end"]-seg["start"] == 470
                            for seg in details["timeline"]))
        self.at(530)
        self.hub.close()
        self.at(1000)
        self.hub = Hub(self.path)
        self.at(1080)
        self.hub.maintain()
        self.assertEqual(self.summary()["state_since"], self.start+1060)
        self.assertEqual(self.details()["windows"]["7d"]["lost_seconds"], 20)

    def test_abrupt_hub_exit_excludes_unobserved_gap(self):
        self.hub.close()
        crash = """
import os, sys
from unittest.mock import patch
from rookery.hub import Hub
with patch('rookery.hub.time.time', return_value=float(sys.argv[2])) as clock:
    hub = Hub(sys.argv[1])
    hub.call('alpha','publish',{'sessions':[]})
    clock.return_value += 4
    hub.call('alpha','publish',{'sessions':[]})
    os._exit(42)
"""
        result = subprocess.run([sys.executable, "-c", crash, str(self.path), str(self.start+1)], timeout=15)
        self.assertEqual(result.returncode, 42)
        self.at(600)
        self.hub = Hub(self.path)
        self.at(620)
        self.beat()
        self.at(625)
        window = self.details()["windows"]["7d"]
        self.assertEqual(window["up_seconds"], 9)
        self.assertEqual(window["lost_seconds"], 0)

    def test_retention_and_history_bound(self):
        self.beat("empty")
        self.beat()
        with patch.object(history, "MAX_EVENTS", 4):
            for i in range(1, 9):
                self.at(i)
                if i % 2:
                    self.hub.call("alpha", "goodbye")
                else:
                    self.beat()
        self.assertEqual(len(self.events()), 4)
        self.assertEqual(self.details()["windows"]["7d"]["up_seconds"], 1)
        self.at(9)
        self.hub.maintain()
        # A retained, explicitly disabled row keeps the node identity. Expired
        # events leave exactly one boundary state; unreferenced nodes disappear.
        sid = "00000000-0000-4000-8000-000000000002"
        self.hub.call("alpha", "publish", {"sessions": [{"id": sid, "provider": "codex", "status": "idle"}]})
        self.hub.call("alpha", "disable", {"target": "alpha/codex:" + sid})
        self.at(history.HORIZON + 100)
        self.hub.maintain()
        self.assertIsNone(self.summary("empty"))
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.details()["windows"]["30d"]["lost_seconds"], history.HORIZON)
        with self.hub._tx(write=False) as db:
            self.assertFalse(db.execute("SELECT 1 FROM node_events WHERE node='empty'").fetchone())

    def test_old_schema_first_heartbeat_unknown_and_metadata_optional(self):
        self.beat()
        with self.hub._tx() as db:
            for table in ("node_events", "node_health", "hub_gaps"):
                db.execute("DROP TABLE " + table)
            db.execute("DELETE FROM metadata WHERE key='hub_observed'")
        self.hub.close()
        self.at(5)
        self.hub = Hub(self.path)
        self.assertTrue(self.summary()["connected"])
        self.assertIsNone(self.summary()["first_heartbeat"])
        self.beat(helper_version="x"*200, platform="Linux\n", slept_seconds=10**400, awake_seconds_since_wake=1)
        self.assertIsNone(self.summary()["platform"])
        self.assertIsNone(self.summary()["helper_version"])
        self.assertIsNone(self.summary()["first_heartbeat"])
