"""Exercise the standalone inventory against a real hub and its snapshot."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid

from rookery.hub import Hub


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "node_rename_preflight.py"


class NodeRenamePreflightTests(unittest.TestCase):
    def run_report(self, database, dest="new"):
        result = subprocess.run([sys.executable, str(SCRIPT), str(database), "old", dest],
                                capture_output=True, text=True, check=True)
        self.assertNotIn("PRIVATE-MESSAGE", result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_live_wal_and_snapshot_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hub.sqlite3"
            hub = Hub(path)
            try:
                actors = {}
                for node in ("old", "peer"):
                    sid = str(uuid.uuid4())
                    actors[node] = f"{node}/claude:{sid}"
                    hub.call(node, "publish", {"sessions": [{"provider": "claude", "id": sid, "status": "idle", "pid": 7}]})
                    hub.call(node, "enroll", {"target": actors[node]})

                active = actors["old"].split(":")[1]
                disabled = str(uuid.uuid4())
                unenrolled = str(uuid.uuid4())
                sessions = [{"provider": "claude", "id": sid, "status": "idle", "pid": 7}
                            for sid in (active, disabled, unenrolled)]
                hub.call("old", "publish", {"sessions": sessions})
                hub.call("old", "disable", {"target": "old/claude:" + disabled})
                hub.call("old", "publish", {"sessions": [sessions[0], sessions[2]]})

                def send(sender, recipient):
                    return hub.call(sender, "send", {"actor": actors[sender], "to": actors[recipient],
                                    "id": str(uuid.uuid4()), "body": "PRIVATE-MESSAGE", "kind": "inform"})["id"]

                inbound = send("peer", "old")
                outbound = send("old", "peer")
                uncertain = send("old", "peer")
                claimed = hub.call("peer", "claim", {"message_id": uncertain})["delivery"]
                hub.call("peer", "result", {"message_id": uncertain, "claim_id": claimed["claim_id"],
                                            "status": "uncertain", "detail": "PRIVATE-MESSAGE"})
                hub.call("old", "claim", {"message_id": inbound})
                read = send("peer", "old")
                hub.call("old", "read", {"actor": actors["old"], "message_ids": [read]})
                done = send("old", "peer")
                hub.call("peer", "ack", {"actor": actors["peer"], "message_id": done})
                live = self.run_report(path)
                self.assertFalse(live["destination_has_hub_state"])
                self.assertEqual(live["old"]["sessions"], {"online": 2, "enrolled": 1, "disabled": 1})
                self.assertEqual(live["old"]["disabled_keys"], ["old/claude:" + disabled])
                self.assertEqual({row["key"]: row["enrolled"] for row in live["old"]["online_sessions"]},
                                 {actors["old"]: True, "old/claude:" + unenrolled: False})
                self.assertEqual(live["old_messages_by_direction_and_status"]["outbound"],
                                 {"pending": 1, "uncertain": 1, "acknowledged": 1})
                rows = {row["id"]: row for row in live["messages_to_review"]}
                self.assertEqual(set(rows), {inbound, outbound, uncertain, read})
                self.assertEqual(rows[inbound]["reasons"], ["dispatching", "unread_inbox"])
                self.assertEqual(rows[outbound]["direction"], "outbound")
                self.assertIn("uncertain", rows[uncertain]["reasons"])
                self.assertTrue(rows[read]["read"])
                self.assertTrue(rows[read]["expires_utc"].endswith("+00:00"))
                backup = Path(tmp) / "backup.sqlite3"
                hub.backup(backup)
            finally:
                hub.close()
            digest = hashlib.sha256(backup.read_bytes()).digest()
            self.assertTrue(self.run_report(backup, "peer")["destination_has_hub_state"])
            self.assertEqual(hashlib.sha256(backup.read_bytes()).digest(), digest)
            self.assertFalse(any(backup.parent.glob("backup.sqlite3-*")))

    def test_missing_input_is_never_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "absent"
            result = subprocess.run([sys.executable, str(SCRIPT), str(missing), "old", "new"], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(missing.exists())
