"""Authenticated dashboard summaries for retained helper nodes."""
import time
from datetime import datetime, timedelta, timezone

from . import node_history
from .common import NODE
from .core import Error


def sessions(hub):
    with hub._tx(write=False) as db:
        now = time.time()
        return {"sessions": hub._fleet_sessions(db, now),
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
        today = datetime.fromtimestamp(now, timezone.utc).date()
        start = today - timedelta(days=29)
        days = {(start + timedelta(days=i)).isoformat(): {"sent": 0, "received": 0} for i in range(30)}
        midnight = datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp()
        totals = {"sent": 0, "received": 0}
        partners = {}
        for direction, local, remote in (("sent", "sender_node", "recipient_node"),
                                         ("received", "recipient_node", "sender_node")):
            for partner, count in db.execute(f"""
                SELECT {remote},COUNT(*) FROM messages WHERE {local}=? GROUP BY {remote}
            """, (node,)):
                totals[direction] += count
                if partner != node:
                    bucket = partners.setdefault(partner, {"node": partner, "sent": 0, "received": 0, "count": 0})
                    bucket[direction] = count
                    bucket["count"] += count
            for day, count in db.execute(f"""
                SELECT date(json_extract(data,'$.created'),'unixepoch'),COUNT(*) FROM messages
                WHERE {local}=? AND json_extract(data,'$.created') BETWEEN ? AND ? GROUP BY 1
            """, (node, midnight, now)):
                days[day][direction] = count
        top = sorted(partners.values(), key=lambda p: (-p["count"], p["node"]))[:8]
        for partner in top:
            partner["available"] = db.execute("SELECT 1 FROM nodes WHERE node=?", (partner["node"],)).fetchone() is not None
        return {"nest": nest, "rooks": hub._fleet_sessions(db, now, node), **totals,
                "activity": [dict(day=day, **counts) for day, counts in days.items()],
                "partners": top, **history}
