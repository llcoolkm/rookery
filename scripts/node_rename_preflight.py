"""Inventory hub v2 routing state before replacing a node identity.

Usage: python3 scripts/node_rename_preflight.py DATABASE OLD NEW
Use a consistent hub backup or the live SQLite file with its WAL available.
The report covers hub rows only. Token registrations and helper-local queues
are stored separately. A successful exit means the inventory completed.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import time


FRESH_SECONDS = 60  # v0.4.0 hub session freshness window.


def node_name(value):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", value):
        raise argparse.ArgumentTypeError("invalid Rookery node name")
    return value


def utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def node_state(db, node, now):
    counts = {}
    for table in ("nodes", "sessions", "legacy_aliases", "requests", "request_expiry", "events"):
        counts[table] = db.execute(f"SELECT count(*) FROM {table} WHERE node=?", (node,)).fetchone()[0]
    for side in ("sender", "recipient"):
        counts[f"messages_as_{side}"] = db.execute(
            f"SELECT count(*) FROM messages WHERE {side}_node=?", (node,)
        ).fetchone()[0]
    sessions = db.execute("""
        SELECT count(*) FILTER (WHERE live=1 AND updated BETWEEN ? AND ?) AS online,
               count(*) FILTER (WHERE enrolled=1) AS enrolled,
               count(*) FILTER (WHERE json_type(enrollment,'$.disabled') IS NOT NULL) AS disabled
          FROM sessions WHERE node=?
    """, (now - FRESH_SECONDS, now, node)).fetchone()
    return {"node": node, "row_counts": counts, "sessions": dict(sessions)}


def inventory(database, old, new):
    if old == new:
        raise ValueError("OLD and NEW must differ")
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        version = db.execute("SELECT value FROM metadata WHERE key='version'").fetchone()
        if version is None or version[0] != "2":
            raise ValueError("unsupported hub database version")
        now = time.time()
        source = node_state(db, old, now)
        source["disabled_keys"] = [row[0] for row in db.execute("""
            SELECT key FROM sessions WHERE node=? AND enrolled=0
              AND json_type(enrollment,'$.disabled') IS NOT NULL ORDER BY key
        """, (old,))]
        source["online_sessions"] = [
            {"key": row["key"], "enrolled": bool(row["enrolled"])} for row in db.execute("""
                SELECT key,enrolled FROM sessions WHERE node=? AND live=1 AND updated BETWEEN ? AND ?
                 ORDER BY key
            """, (old, now - FRESH_SECONDS, now))
        ]
        destination = node_state(db, new, now)
        rows = db.execute("""
            SELECT id, sender_node, recipient_node, status, expires,
                   json_extract(data,'$.kind') AS kind,
                   json_extract(data,'$.sender') AS sender,
                   json_extract(data,'$.recipient') AS recipient,
                   json_extract(data,'$.read_at') IS NOT NULL AS read,
                   json_extract(data,'$.received_by_host') AS received_by_host
              FROM messages WHERE recipient_node=? OR sender_node=?
             ORDER BY seq
        """, (old, old))
        counts = {"inbound": {}, "outbound": {}, "within_old": {}}
        review = []
        for row in rows:
            if row["sender_node"] == old:
                direction = "within_old" if row["recipient_node"] == old else "outbound"
            else:
                direction = "inbound"
            status = row["status"]
            by_status = counts[direction]
            by_status[status] = by_status.get(status, 0) + 1
            reasons = []
            if status in ("pending", "read", "dispatching", "uncertain"):
                reasons.append(status)
            if not row["read"] and status not in ("acknowledged", "replied", "cancelled"):
                reasons.append("unread_inbox")
            if row["kind"] == "ask" and row["expires"] > now and status not in ("expired", "replied", "cancelled"):
                reasons.append("unexpired_ask_without_reply")
            if reasons:
                review.append({"direction": direction, "id": row["id"], "sender": row["sender"],
                               "recipient": row["recipient"], "kind": row["kind"], "status": status,
                               "expires_utc": utc(row["expires"]), "read": bool(row["read"]),
                               "received_by_host": bool(row["received_by_host"]), "reasons": reasons})
    return {"observed_utc": utc(now), "old": source, "new": destination,
            "destination_has_hub_state": any(destination["row_counts"].values()),
            "old_messages_by_direction_and_status": counts, "messages_to_review": review}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("database", type=Path)
    parser.add_argument("old", type=node_name)
    parser.add_argument("new", type=node_name)
    args = parser.parse_args()
    try:
        result = inventory(args.database, args.old, args.new)
    except (sqlite3.Error, OSError, ValueError) as exc:
        parser.exit(1, f"Preflight failed: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
