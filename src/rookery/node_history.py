"""Helper availability measured in hub time. All operations use the caller's transaction."""
import json
import re

FRESH = 60
DAY = 86400
HORIZON = 30 * DAY
MAX_EVENTS = 4096  # per helper; excess churn shortens observed coverage

SCHEMA = """
    CREATE TABLE IF NOT EXISTS node_health(
        node TEXT PRIMARY KEY REFERENCES nodes(node) ON DELETE CASCADE,
        first_heartbeat REAL, helper_version TEXT, platform TEXT, watch_from REAL,
        discovery_errors TEXT);
    CREATE TABLE IF NOT EXISTS node_events(
        node TEXT NOT NULL REFERENCES nodes(node) ON DELETE CASCADE,
        state TEXT NOT NULL CHECK(state IN ('up','down')), at REAL NOT NULL, reason TEXT);
    CREATE INDEX IF NOT EXISTS node_events_time ON node_events(node,at);
    CREATE TABLE IF NOT EXISTS hub_gaps(start REAL NOT NULL,end REAL NOT NULL);
"""


def _event(db, node, at):
    return db.execute("SELECT state,reason,at FROM node_events WHERE node=? AND at<=? "
                      "ORDER BY at DESC,rowid DESC LIMIT 1", (node, at)).fetchone()


def _record(db, node, at, state, reason=None):
    old = _event(db, node, at)
    if old and (old["state"], old["reason"]) == (state, reason):
        return
    db.execute("INSERT INTO node_events VALUES (?,?,?,?)", (node, state, at, reason))
    db.execute("DELETE FROM node_events WHERE rowid IN (SELECT rowid FROM node_events WHERE node=? "
               "ORDER BY at DESC,rowid DESC LIMIT -1 OFFSET ?)", (node, MAX_EVENTS))


def startup(db, now):
    previous = db.execute("SELECT value FROM metadata WHERE key='hub_observed'").fetchone()
    if previous:
        # A crash can happen between observations. Prefer a conservative unknown
        # interval to billing the last unobserved seconds as helper downtime.
        # A committed heartbeat or transition after the periodic checkpoint
        # is also positive evidence that this hub was still running.
        last = db.execute("""
            SELECT max(t) FROM (SELECT ? AS t UNION ALL SELECT max(updated) FROM nodes WHERE updated<=?
                                UNION ALL SELECT max(at) FROM node_events WHERE at<=?)
            """, (float(previous[0]), now, now)).fetchone()[0]
        if last < now:
            # Repeated startups with no intervening observation describe a
            # single gap. Bound pathological restart churn conservatively.
            prior = db.execute("SELECT rowid FROM hub_gaps WHERE end=? ORDER BY rowid DESC LIMIT 1", (last,)).fetchone()
            if prior:
                db.execute("UPDATE hub_gaps SET end=? WHERE rowid=?", (now, prior[0]))
            else:
                db.execute("INSERT INTO hub_gaps VALUES (?,?)", (last, now))
            oldest = db.execute("SELECT end FROM hub_gaps ORDER BY end DESC LIMIT 1 OFFSET ?", (MAX_EVENTS-1,)).fetchone()
            if oldest:
                cutoff = oldest[0]
                db.execute("DELETE FROM hub_gaps WHERE end<?", (cutoff,))
                db.execute("UPDATE hub_gaps SET start=min(start,?) WHERE end=?", (now-HORIZON, cutoff))
    db.execute("INSERT OR REPLACE INTO metadata VALUES ('hub_observed',?)", (str(now),))
    db.execute("INSERT OR IGNORE INTO node_health(node) SELECT node FROM nodes")
    for row in db.execute("SELECT node,updated FROM nodes"):
        node = row["node"]
        old = _event(db, node, now)
        if old is None or old["state"] == "up" or old["reason"] == "unknown":
            if 0 <= now - row["updated"] <= FRESH:
                _record(db, node, now, "up")
            else:
                # The last heartbeat expired while unobserved. Start a fresh
                # observation window; a lost interval can only start after it.
                _record(db, node, now, "down", "unknown")
                db.execute("UPDATE node_health SET watch_from=? WHERE node=?", (now, node))


def _mark_lost(db, node, deadline, now):
    if now <= deadline:
        return
    old = _event(db, node, now)
    if old is None or old["state"] == "up" or old["reason"] == "unknown":
        _record(db, node, deadline, "down", "lost")


def _finish_previous(db, node, previous, now):
    if previous is not None and now - previous > FRESH:
        row = db.execute("SELECT watch_from FROM node_health WHERE node=?", (node,)).fetchone()
        observed = row[0] if row and row[0] is not None else previous
        _mark_lost(db, node, max(previous, observed) + FRESH, now)


def goodbye(db, node, now):
    row = db.execute("SELECT updated FROM nodes WHERE node=?", (node,)).fetchone()
    if row is not None:
        _finish_previous(db, node, row[0], now)
        _record(db, node, now, "down", "stopped")


def maintain(db, now, *, force=False):
    checkpoint = db.execute("UPDATE metadata SET value=? WHERE key='hub_observed' AND CAST(value AS REAL)<=?",
                            (str(now), now - 15))
    if not force and not checkpoint.rowcount:
        return
    for row in db.execute("SELECT n.node,max(n.updated,coalesce(h.watch_from,n.updated)) AS observed "
                          "FROM nodes n JOIN node_health h USING(node) WHERE n.updated<?", (now - FRESH,)):
        _mark_lost(db, row["node"], row["observed"] + FRESH, now)


def prune(db, now):
    # One predecessor per helper supplies the state at the retention boundary.
    db.execute("DELETE FROM node_events WHERE at<? AND rowid NOT IN (SELECT ("
               "SELECT e.rowid FROM node_events e WHERE e.node=n.node AND e.at<? "
               "ORDER BY e.at DESC,e.rowid DESC LIMIT 1) FROM nodes n WHERE EXISTS "
               "(SELECT 1 FROM node_events e WHERE e.node=n.node AND e.at<?))",
               (now - HORIZON,) * 3)
    db.execute("DELETE FROM hub_gaps WHERE end<=?", (now - HORIZON,))


def _text(value):
    if isinstance(value, str) and value.strip() and value.isprintable() and len(value.encode()) <= 128:
        return value
    return None


# Codes a helper may publish for a provider it cannot discover. Anything else
# is shown generically, so helpers never put free text in other nodes' views.
DISCOVERY_CODES = {"executable not found"}
PROVIDER_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")


def _discovery_errors(value):
    if not isinstance(value, dict):
        return None
    clean = {name: code if code in DISCOVERY_CODES else "discovery unavailable"
             for name, code in sorted(value.items())[:16]
             if isinstance(name, str) and PROVIDER_NAME.match(name)}
    return json.dumps(clean, sort_keys=True) if clean else None


def discovery_errors(db, node):
    """The provider discovery failures the node reported with its last heartbeat."""
    row = db.execute("SELECT discovery_errors FROM node_health WHERE node=?", (node,)).fetchone()
    return json.loads(row[0]) if row and row[0] else {}


def heartbeat(db, node, previous, now, data):
    _finish_previous(db, node, previous, now)
    db.execute("INSERT INTO node_health(node,first_heartbeat,helper_version,platform,discovery_errors) "
               "VALUES (?,?,?,?,?) "
               "ON CONFLICT(node) DO UPDATE SET helper_version=excluded.helper_version,"
               "platform=excluded.platform,discovery_errors=excluded.discovery_errors,watch_from=NULL",
               (node, now, _text(data.get("helper_version")), _text(data.get("platform")),
                _discovery_errors(data.get("errors"))))
    slept, awake = data.get("slept_seconds"), data.get("awake_seconds_since_wake")
    if previous is not None and all(type(t) in (float, int) and 0 <= t < 2**53 for t in (slept, awake)):
        # Both endpoints use the hub clock. Clamp helper-reported durations to
        # the currently unconfirmed heartbeat interval and retained history.
        end = now - awake
        start = max(end - slept, previous, now - HORIZON)
        if start < end:
            old = _event(db, node, start)
            after = _event(db, node, end)
            stopped = db.execute("SELECT 1 FROM node_events WHERE node=? AND at>=? AND at<=? "
                                 "AND reason='stopped' LIMIT 1", (node, previous, now)).fetchone()
            if old and after and not stopped and old["reason"] != "stopped":
                db.execute("DELETE FROM node_events WHERE node=? AND at>? AND at<=?", (node, start, end))
                _record(db, node, start, "down", "asleep")
                if end < now:
                    _record(db, node, end, after["state"], after["reason"])
    _record(db, node, now, "up")


def _rows(db, now, node):
    sql = """SELECT n.node,n.updated,h.first_heartbeat,h.helper_version,h.platform,h.watch_from,
                    h.discovery_errors,
                    e.state,e.reason,e.at FROM nodes n LEFT JOIN node_health h USING(node)
             LEFT JOIN node_events e ON e.rowid=(SELECT x.rowid FROM node_events x
                 WHERE x.node=n.node AND x.at<=? ORDER BY x.at DESC,x.rowid DESC LIMIT 1)"""
    if node is None:
        return db.execute(sql + " ORDER BY n.node", (now,))
    return db.execute(sql + " WHERE n.node=?", (now, node))


def _current(row, now):
    fresh = 0 <= now - row["updated"] <= FRESH
    if row["state"] == "down" and row["reason"] != "unknown":
        return False, row["reason"], row["at"]
    if fresh:
        return True, None, row["at"]
    deadline = max(row["updated"], row["watch_from"] or row["updated"]) + FRESH
    return (False, "lost", deadline) if now > deadline else (False, "unknown", row["at"])


def _timeline(db, row, now):
    start = now - HORIZON
    node = row["node"]
    initial = _event(db, node, start)
    # Position changes precede gap boundaries at the same instant.
    changes = [(start, "unknown", "unknown")]
    if initial:
        changes.append((start, initial["state"], initial["reason"]))
    changes.extend(tuple(r) for r in db.execute(
        "SELECT at,state,reason FROM node_events WHERE node=? AND at>? AND at<=? ORDER BY at,rowid", (node, start, now)))
    connected, reason, since = _current(row, now)
    if not connected and reason == "lost" and row["reason"] != "lost":
        changes.append((max(start, since), "down", "lost"))
    for gap in db.execute("SELECT start,end FROM hub_gaps WHERE end>? AND start<?", (start, now)):
        changes.extend([(max(start, gap["start"]), "gap", 1), (min(now, gap["end"]), "gap", -1)])
    changes.append((now, "end", None))
    result = []
    pos, state, reason, gaps = start, "unknown", "unknown", 0
    for at, transition, detail in sorted(changes, key=lambda change: change[0]):
        if at > pos:
            effective = ("unknown", "hub_down") if gaps else (state, reason)
            if effective == ("down", "unknown"):
                effective = ("unknown", "unknown")
            if result and (result[-1]["state"], result[-1]["reason"]) == effective:
                result[-1]["end"] = at
            else:
                result.append({"start": pos, "end": at, "state": effective[0], "reason": effective[1]})
        if transition == "gap":
            gaps += detail
        else:
            state, reason = transition, detail
        pos = at
    return result


def _window(timeline, start):
    totals = dict.fromkeys(("up_seconds", "lost_seconds", "stopped_seconds", "asleep_seconds", "unknown_seconds"), 0.)
    for interval in timeline:
        seconds = max(0, interval["end"] - max(start, interval["start"]))
        category = interval["reason"] if interval["state"] == "down" else interval["state"]
        totals[category + "_seconds"] += seconds
    observed = totals["up_seconds"] + totals["lost_seconds"]
    totals["uptime_pct"] = 100 * totals["up_seconds"] / observed if observed else None
    return totals


def history(db, node, now):
    row = _rows(db, now, node).fetchone()
    if row is None:
        return None
    timeline = _timeline(db, row, now)
    return {"timeline": timeline, "windows": {f"{days}d": _window(timeline, now - days * DAY) for days in (7, 30)}}


def summaries(db, now, node=None, *, include_uptime=True):
    result = []
    for row in _rows(db, now, node):
        connected, reason, since = _current(row, now)
        item = {"node": row["node"], "last_seen": row["updated"], "connected": connected, "reason": reason,
                "state_since": since, **{k: row[k] for k in ("first_heartbeat", "helper_version", "platform")},
                "discovery_errors": json.loads(row["discovery_errors"]) if row["discovery_errors"] else {}}
        if include_uptime:
            timeline = _timeline(db, row, now)
            for days in (7, 30):
                item[f"uptime_{days}d"] = _window(timeline, now - days * DAY)["uptime_pct"]
        result.append(item)
    return result
