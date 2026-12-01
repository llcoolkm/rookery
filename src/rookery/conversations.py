"""Read-only operator view of the hub's retained message history."""
import asyncio
import base64
import binascii
import re
import time
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from urllib.parse import parse_qs

from .common import NODE, address, canonical_id
from .core import Error
from .hub import MESSAGE_BODY_RETENTION, TERMINAL, Unavailable, _session_presence, authenticate_hash_file, display_session_name, encoded

PAGE_SIZE = 40
PROVIDERS = {"claude", "codex", "agy"}
THEMES = ("corvids-vibrant", "corvids-photo", "robots", "fruit", "emblems", "humans-tile")
STATES = TERMINAL | {"pending", "read", "dispatching"}
LOCAL_HOST = re.compile(rb"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", re.I)
ASSETS = {
    "/": ("index.html", b"text/html; charset=utf-8"),
    "/app.js": ("app.js", b"text/javascript; charset=utf-8"),
    "/themes/themes.js": ("themes/themes.js", b"text/javascript; charset=utf-8"),
    "/ordering.mjs": ("ordering.mjs", b"text/javascript; charset=utf-8"),
    "/profile.mjs": ("profile.mjs", b"text/javascript; charset=utf-8"),
    "/portraits.mjs": ("portraits.mjs", b"text/javascript; charset=utf-8"),
    "/sessions.js": ("sessions.js", b"text/javascript; charset=utf-8"),
    "/style.css": ("style.css", b"text/css; charset=utf-8"),
}


def _participant(key, name):
    host, identity = key.split("/", 1)
    provider = identity.partition(":")[0]
    return {"id": key, "name": display_session_name(name, identity), "host": host,
            "provider": provider if provider in PROVIDERS else None}


def _thread_page(hub, query):
    try:
        if len(query) > 2048:
            raise ValueError()
        params = parse_qs(query.decode("ascii"), keep_blank_values=True, strict_parsing=True, errors="strict")
        if params.keys() - {"host", "agent", "status", "before", "provider", "node", "open_asks", "q"} or any(
            len(values) != 1 or len(values[0]) > 256 for values in params.values()
        ):
            raise ValueError()
        filters = {name: params.get(name, [""])[0].casefold() for name in
                   ("host", "agent", "status", "provider", "node", "open_asks", "q")}
        before = int(params.get("before", [""])[0] or 2**63 - 1)
        if ((filters["status"] and filters["status"] not in STATES)
                or (filters["provider"] and filters["provider"] not in PROVIDERS)
                or (filters["node"] and not NODE.fullmatch(filters["node"]))
                or filters["open_asks"] not in ("", "0", "1")
                or not 1 <= before <= 2**63 - 1):
            raise ValueError()
    except (UnicodeError, ValueError):
        raise Error("invalid conversation filters") from None

    now = time.time()
    with hub._tx(write=False) as db:
        # SQLite's built-in lower() only handles ASCII.
        db.create_function("casefold", 1, lambda text: text.casefold() if text is not None else None,
                           deterministic=True)
        rows = db.execute("""
            WITH addressed AS (
                SELECT seq, data, status, expires, retained, terminal_at,
                    json_extract(data,'$.sender') AS sender, json_extract(data,'$.recipient') AS recipient
                FROM messages
            ), latest AS (
                SELECT MIN(seq) AS first_seq, MAX(seq) AS seq, COUNT(*) AS count,
                    SUM(json_extract(data,'$.read_at') IS NULL
                        AND status IN ('pending','dispatching')) AS unread,
                    SUM(json_extract(data,'$.kind')='ask' AND expires>:now
                        AND status NOT IN ('replied','expired','failed','cancelled')) AS open_asks,
                    MAX(CASE WHEN :q<>'' AND retained=1 AND (terminal_at IS NULL OR terminal_at>=:cutoff)
                        THEN instr(casefold(json_extract(data,'$.body')), :q) ELSE 0 END) AS body_match
                FROM addressed
                GROUP BY min(sender,recipient), max(sender,recipient)
                HAVING MAX(seq) < :before
            ), threads AS (
                SELECT first.id,
                    json_extract(m.data,'$.sender') AS sender,
                    json_extract(m.data,'$.recipient') AS recipient,
                    json_extract(m.data,'$.created') AS created,
                    CASE WHEN m.retained=1 AND (m.terminal_at IS NULL OR m.terminal_at>=:cutoff)
                         THEN substr(json_extract(m.data,'$.body'),1,160) END AS preview,
                    m.sender_node, m.recipient_node, m.status, latest.count, latest.unread,
                    latest.open_asks, latest.body_match, m.seq
                FROM latest JOIN messages m USING (seq) JOIN messages first ON first.seq=latest.first_seq
            )
            SELECT t.*, json_extract(s.data,'$.name') AS sender_name,
                json_extract(r.data,'$.name') AS recipient_name
            FROM threads t
            LEFT JOIN sessions s ON s.key=t.sender
            LEFT JOIN sessions r ON r.key=t.recipient
            WHERE (:status='' OR t.status=:status)
              AND (:host='' OR instr(t.sender_node,:host) OR instr(t.recipient_node,:host))
              AND (:node='' OR :node IN (t.sender_node,t.recipient_node))
              AND (:provider='' OR instr(t.sender,'/' || :provider || ':')
                   OR instr(t.recipient,'/' || :provider || ':'))
              AND (:open_asks<>'1' OR t.open_asks>0)
              AND (:agent='' OR instr(casefold(t.sender),:agent) OR instr(casefold(t.recipient),:agent)
                   OR instr(casefold(json_extract(s.data,'$.name')),:agent)
                   OR instr(casefold(json_extract(r.data,'$.name')),:agent))
              AND (:q='' OR t.body_match>0 OR instr(casefold(t.sender),:q) OR instr(casefold(t.recipient),:q)
                   OR instr(casefold(json_extract(s.data,'$.name')),:q)
                   OR instr(casefold(json_extract(r.data,'$.name')),:q))
            ORDER BY t.seq DESC LIMIT :limit
            """, {**filters, "now": now, "cutoff": now - MESSAGE_BODY_RETENTION,
                  "before": before, "limit": PAGE_SIZE + 1}).fetchall()
        threads = [{
            "id": row["id"],
            "sender": _participant(row["sender"], row["sender_name"]),
            "recipient": _participant(row["recipient"], row["recipient_name"]),
            "created": row["created"],
            "status": row["status"],
            "count": row["count"],
            "unread": row["unread"],
            "open_asks": row["open_asks"],
            "preview": row["preview"],
        } for row in rows[:PAGE_SIZE]]
    return {"threads": threads, "next_before": rows[PAGE_SIZE - 1]["seq"] if len(rows) > PAGE_SIZE else None}


def _transcript(hub, thread_id):
    canonical_id(thread_id)
    cutoff = time.time() - MESSAGE_BODY_RETENTION
    with hub._tx(write=False) as db:
        # The list uses the earliest message UUID as a permanent pair handle.
        # Old reply-chain links also identify a message in that same pair.
        anchor = db.execute("""
            SELECT json_extract(data,'$.sender'), json_extract(data,'$.recipient'), sender_node, recipient_node
            FROM messages WHERE id=?
            """, (thread_id,)).fetchone()
        if anchor is None:
            return {"messages": []}
        sender, recipient, sender_node, recipient_node = anchor
        rows = db.execute("""
            SELECT m.id, m.status, m.expires,
                json_extract(m.data,'$.conversation') AS conversation,
                json_extract(m.data,'$.sender') AS sender,
                json_extract(m.data,'$.recipient') AS recipient,
                json_extract(s.data,'$.name') AS sender_name,
                json_extract(r.data,'$.name') AS recipient_name,
                json_extract(m.data,'$.created') AS created,
                json_extract(m.data,'$.kind') AS kind,
                json_extract(m.data,'$.in_reply_to') AS in_reply_to,
                CASE WHEN retained=1 AND (terminal_at IS NULL OR terminal_at>=:cutoff)
                     THEN json_extract(m.data,'$.body') END AS body
            FROM messages m
            LEFT JOIN sessions s ON s.key=json_extract(m.data,'$.sender')
            LEFT JOIN sessions r ON r.key=json_extract(m.data,'$.recipient')
            WHERE (m.sender_node=:sender_node AND m.recipient_node=:recipient_node
                   AND json_extract(m.data,'$.sender')=:sender AND json_extract(m.data,'$.recipient')=:recipient)
               OR (m.sender_node=:recipient_node AND m.recipient_node=:sender_node
                   AND json_extract(m.data,'$.sender')=:recipient AND json_extract(m.data,'$.recipient')=:sender)
            ORDER BY created,seq
            """, {"cutoff": cutoff, "sender_node": sender_node, "recipient_node": recipient_node,
                  "sender": sender, "recipient": recipient}).fetchall()
        return {"messages": [{
            "id": row["id"],
            "sender": _participant(row["sender"], row["sender_name"]),
            "recipient": _participant(row["recipient"], row["recipient_name"]),
            "created": row["created"],
            "status": row["status"],
            "kind": row["kind"],
            "expires": row["expires"],
            "conversation": row["conversation"],
            "in_reply_to": row["in_reply_to"],
            "body": row["body"],
        } for row in rows]}


def _session_profile(hub, key):
    node, _, _ = address(key)
    now = time.time()
    # The hub records the latest presence observation, not session creation or
    # historical online intervals. Retained message metadata supplies the dates.
    today = int(now // 86400)
    day_counts = {}
    totals = {direction: {"total": 0, "ask": 0, "reply": 0, "inform": 0} for direction in ("sent", "received")}
    open_asks = {"sent": 0, "received": 0}
    outcomes = dict.fromkeys(("replied", "submitted", "expired", "failed"), 0)
    partners, recent, reply_seconds = {}, [], []
    first_seen = None
    with hub._tx(write=False) as db:
        row = db.execute("SELECT data,updated,live FROM sessions WHERE key=?", (key,)).fetchone()
        presence = _session_presence(row, now) if row else {}
        session = {**_participant(key, presence.get("name")), "online": presence.get("online", False),
                   "status": presence.get("status", "unknown"), "status_since": presence.get("status_since"),
                   "last_seen": row["updated"] if row else None}
        rows = db.execute("""
            WITH activity AS (
                SELECT seq, id, status, expires, json_extract(data,'$.created') AS created,
                    json_extract(data,'$.kind') AS kind, json_extract(data,'$.in_reply_to') AS parent,
                    CASE WHEN json_extract(data,'$.sender')=:key THEN 'sent' ELSE 'received' END AS direction,
                    CASE WHEN json_extract(data,'$.sender')=:key THEN json_extract(data,'$.recipient')
                         ELSE json_extract(data,'$.sender') END AS partner
                FROM messages
                WHERE (sender_node=:node AND json_extract(data,'$.sender')=:key)
                   OR (recipient_node=:node AND json_extract(data,'$.recipient')=:key)
            )
            SELECT a.*, json_extract(s.data,'$.name') AS partner_name,
                first_value(a.id) OVER (PARTITION BY a.partner ORDER BY a.seq) AS pair_id,
                coalesce(json_extract(ask.data,'$.received_at'),json_extract(ask.data,'$.read_at')) AS received_at
            FROM activity a
            LEFT JOIN sessions s ON s.key=a.partner
            LEFT JOIN messages ask ON a.kind='reply' AND a.direction='sent' AND ask.id=a.parent
                AND json_extract(ask.data,'$.kind')='ask' AND json_extract(ask.data,'$.recipient')=:key
            ORDER BY a.created DESC,a.seq DESC
            """, {"node": node, "key": key})
        for item in rows:
            direction, kind, status = item["direction"], item["kind"], item["status"]
            totals[direction]["total"] += 1
            totals[direction][kind] += 1
            if status in outcomes:
                outcomes[status] += 1
            if kind == "ask" and item["expires"] > now and status not in {"replied", "expired", "failed", "cancelled"}:
                open_asks[direction] += 1
            created = item["created"]
            first_seen = created  # Newest first.
            if item["received_at"] is not None and item["received_at"] <= created:
                reply_seconds.append(created - item["received_at"])
            day = int(created // 86400)
            if today - 89 <= day <= today:
                day_counts.setdefault(day, {"sent": 0, "received": 0})[direction] += 1
            partner_key = item["partner"]
            if partner_key not in partners:
                partners[partner_key] = {"session": _participant(partner_key, item["partner_name"]),
                                         "count": 0, "conversation": item["pair_id"]}
            partner = partners[partner_key]
            partner["count"] += 1
            if len(recent) < 10:
                recent.append({"id": item["id"], "created": created, "direction": direction,
                               "kind": kind, "status": status, "partner": partner["session"],
                               "conversation": item["pair_id"]})
        if not row and not recent:
            return None
        if recent:
            # Load bodies only for the activity rows actually shown. Use the
            # transcript's retention cutoff even when maintenance has not run.
            ids = [m["id"] for m in recent]
            marks = ",".join("?" for _ in ids)
            bodies = dict(db.execute(f"""
                SELECT id, CASE WHEN retained=1 AND (terminal_at IS NULL OR terminal_at>=?)
                                THEN json_extract(data,'$.body') END
                FROM messages WHERE id IN ({marks})
                """, (now - MESSAGE_BODY_RETENTION, *ids)))
            for message in recent:
                message["body"] = bodies[message["id"]]
    days = range(max(int(first_seen // 86400), today - 89), today + 1) if first_seen is not None else ()
    activity = [{"day": (date(1970, 1, 1) + timedelta(days=day)).isoformat(),
                 **day_counts.get(day, {"sent": 0, "received": 0})} for day in days]
    return {"session": session, **totals, "open_asks": open_asks, "outcomes": outcomes,
            "first_seen": first_seen, "first_seen_source": "first_message" if first_seen is not None else None,
            "age_seconds": max(0, now - first_seen) if first_seen is not None else None, "activity": activity,
            "response_time": {"samples": len(reply_seconds), "median_seconds": median(reply_seconds)
                              if len(reply_seconds) >= 3 else None},
            "partners": sorted(partners.values(), key=lambda p: (-p["count"], p["session"]["id"]))[:8],
            "recent": recent}


def _authorized(headers, password_hashes):
    values = [value for key, value in headers if key == b"authorization"]
    if len(values) != 1 or not values[0].startswith(b"Basic ") or len(values[0]) > 5500:
        return False
    try:
        username, _, password = base64.b64decode(values[0][6:], validate=True).decode("ascii").partition(":")
    except (binascii.Error, UnicodeError):
        return False
    return username == "viewer" and authenticate_hash_file(password_hashes, "Bearer " + password) == "viewer"


def _host_allowed(value, hosts):
    if LOCAL_HOST.fullmatch(value):
        return True
    name, _, port = value.lower().partition(b":")
    return name in hosts and (not port or (port.isdigit() and len(port) <= 5))


def create_conversations_app(hub, password_hashes, hosts=()):
    hosts = frozenset(host.lower().encode("ascii") for host in hosts)
    assets_dir = Path(__file__).with_name("conversations_ui")
    assets = {path: ((assets_dir / name).read_bytes(), mime) for path, (name, mime) in ASSETS.items()}
    for theme in THEMES:
        for size in ("64", "128"):
            for tile in (assets_dir / "themes" / theme / size).glob("*.webp"):
                assets["/" + tile.relative_to(assets_dir).as_posix()] = (tile.read_bytes(), b"image/webp")
    for badge in (*PROVIDERS, "unknown"):
        path = f"themes/badges/{badge}.svg"
        assets["/" + path] = ((assets_dir / path).read_bytes(), b"image/svg+xml")
    password_hashes = Path(password_hashes)

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return

        async def respond(code, payload, mime=b"application/json", extra=()):
            headers = [
                (b"content-type", mime),
                (b"cache-control", b"no-store"),
                (b"x-content-type-options", b"nosniff"),
                (b"referrer-policy", b"no-referrer"),
                (b"cross-origin-resource-policy", b"same-origin"),
                (b"cross-origin-opener-policy", b"same-origin"),
                (b"content-security-policy",
                 b"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                 b"img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
                *extra,
            ]
            await send({"type": "http.response.start", "status": code, "headers": headers})
            body = payload if isinstance(payload, bytes) else encoded(payload).encode()
            await send({"type": "http.response.body", "body": body})

        headers = scope.get("headers", [])
        requested = [value for key, value in headers if key == b"host"]
        if len(requested) != 1 or not _host_allowed(requested[0], hosts):
            await respond(400, {"error": "host not allowed"})
            return
        sites = [value for key, value in headers if key == b"sec-fetch-site"]
        if sites and sites not in ([b"same-origin"], [b"none"]):
            await respond(403, {"error": "cross-origin request refused"})
            return
        if not _authorized(headers, password_hashes):
            await respond(401, {"error": "authentication required"},
                          extra=[(b"www-authenticate", b'Basic realm="Rookery Conversations"')])
            return
        if scope.get("method") != "GET":
            await respond(405, {"error": "method not allowed"}, extra=[(b"allow", b"GET")])
            return
        path = scope["path"]
        try:
            if path in assets:
                await respond(200, *assets[path])
            elif path == "/api/conversations":
                await respond(200, await asyncio.to_thread(_thread_page, hub, scope.get("query_string", b"")))
            elif path == "/sessions":
                await respond(200, {"sessions": await asyncio.to_thread(hub.fleet_sessions)})
            elif path.startswith("/api/sessions/"):
                profile = await asyncio.to_thread(_session_profile, hub, path.removeprefix("/api/sessions/"))
                if profile is None:
                    await respond(404, {"error": "session not found"})
                else:
                    await respond(200, profile)
            elif path.startswith("/api/conversations/"):
                result = await asyncio.to_thread(_transcript, hub, path.removeprefix("/api/conversations/"))
                if result["messages"]:
                    await respond(200, result)
                else:
                    await respond(404, {"error": "conversation not found"})
            else:
                await respond(404, {"error": "not found"})
        except Unavailable:
            await respond(503, {"error": "hub storage unavailable"})
        except Error:
            await respond(400, {"error": "invalid conversation request"})

    return app
