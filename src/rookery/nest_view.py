"""Authenticated dashboard summaries for retained helper nodes."""
import time
from datetime import date, timedelta

from . import node_history
from .common import NODE
from .core import Error


class ActivitySeries:
    """Zero-filled UTC days for the short bar chart or 26-week calendar."""
    def __init__(self, first, now):
        today = int(now // 86400)
        self.granularity = "calendar" if first is not None and now - first > 30 * 86400 else "day"
        if self.granularity == "calendar":
            # 1970-01-01 was Thursday (Monday=0).
            current_monday = today - (today + 3) % 7
            start_day = current_monday - 25 * 7
        else:
            start_day = int(first // 86400) if first is not None else today + 1
        self.start = start_day * 86400
        self.rows = [{"day": (date(1970, 1, 1) + timedelta(days=day)).isoformat(),
                      "sent": 0, "received": 0} for day in range(start_day, today + 1)]

    def add_day(self, day, direction, count):
        index = day - self.start // 86400
        self.rows[index][direction] += count


def sessions(hub):
    with hub._tx(write=False) as db:
        now = time.time()
        seq = db.execute("SELECT seq FROM sqlite_sequence WHERE name='messages'").fetchone()
        return {"sessions": hub._fleet_sessions(db, now), "latest_caw": seq[0] if seq else 0,
                "nodes": node_history.summaries(db, now, include_uptime=False)}


def overview(hub):
    with hub._tx(write=False) as db:
        now = time.time()
        nodes = {row["node"]: dict(row, online_rooks=0, total_rooks=0, caws_7d=0)
                 for row in node_history.summaries(db, now)}
        rosters = db.execute("""
            SELECT node,COUNT(*),SUM(live AND updated BETWEEN ? AND ?) FROM sessions GROUP BY node
        """, (now - node_history.FRESH, now))
        for node, total, online in rosters:
            if node in nodes:
                nodes[node].update(total_rooks=total, online_rooks=online)
        pairs = db.execute("""
            SELECT sender_node,recipient_node,COUNT(*) FROM messages
            WHERE json_extract(data,'$.created') BETWEEN ? AND ?
            GROUP BY sender_node,recipient_node
        """, (now - 7 * 86400, now))
        for sender, recipient, count in pairs:
            for node in {sender, recipient}:
                if node in nodes:
                    nodes[node]["caws_7d"] += count
        return {"nodes": list(nodes.values())}


def detail(hub, node):
    if not NODE.fullmatch(node):
        raise Error("invalid node")
    with hub._tx(write=False) as db:
        now = time.time()
        nests = node_history.summaries(db, now, node, include_uptime=False)
        if not nests:
            return None
        history = node_history.history(db, node, now)
        nest = dict(nests[0], uptime_7d=history["windows"]["7d"]["uptime_pct"],
                    uptime_30d=history["windows"]["30d"]["uptime_pct"])
        first = nest["first_heartbeat"] if nest["first_heartbeat"] is not None else nest["last_seen"]
        totals = {"sent": 0, "received": 0}
        partners = {}
        for direction, local, remote in (("sent", "sender_node", "recipient_node"),
                                         ("received", "recipient_node", "sender_node")):
            for partner, count, earliest in db.execute(f"""
                SELECT {remote},COUNT(*),MIN(json_extract(data,'$.created')) FROM messages
                WHERE {local}=? GROUP BY {remote}
            """, (node,)):
                first = min(first, earliest)
                totals[direction] += count
                if partner != node:
                    bucket = partners.setdefault(partner, {"node": partner, "sent": 0, "received": 0, "count": 0})
                    bucket[direction] = count
                    bucket["count"] += count
        activity = ActivitySeries(first, now)
        for direction, local in (("sent", "sender_node"), ("received", "recipient_node")):
            for day, count in db.execute(f"""
                SELECT CAST(json_extract(data,'$.created')/86400 AS INTEGER),COUNT(*) FROM messages
                WHERE {local}=? AND json_extract(data,'$.created') BETWEEN ? AND ? GROUP BY 1
            """, (node, activity.start, now)):
                activity.add_day(day, direction, count)
        top = sorted(partners.values(), key=lambda p: (-p["count"], p["node"]))[:8]
        for partner in top:
            partner["available"] = db.execute("SELECT 1 FROM nodes WHERE node=?", (partner["node"],)).fetchone() is not None
        return {"nest": nest, "rooks": hub._fleet_sessions(db, now, node), **totals,
                "activity": activity.rows, "activity_granularity": activity.granularity,
                "partners": top, **history}
