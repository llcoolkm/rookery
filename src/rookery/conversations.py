"""Read-only operator view of the hub's retained message history."""
import asyncio
import base64
import binascii
import ipaddress
import re
import time
from pathlib import Path
from urllib.parse import parse_qs

from . import nest_view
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
    "/flight.mjs": ("flight.mjs", b"text/javascript; charset=utf-8"),
    "/sortable.mjs": ("sortable.mjs", b"text/javascript; charset=utf-8"),
    "/ordering.mjs": ("ordering.mjs", b"text/javascript; charset=utf-8"),
    "/calls.mjs": ("calls.mjs", b"text/javascript; charset=utf-8"),
    "/calls/CREDITS.md": ("calls/CREDITS.md", b"text/plain; charset=utf-8"),
    **{f"/calls/{species}.ogg": (f"calls/{species}.ogg", b"audio/ogg")
       for species in ("rook", "raven", "crow", "jackdaw", "magpie", "jay", "chough", "nutcracker")},
    "/nests.mjs": ("nests.mjs", b"text/javascript; charset=utf-8"),
    "/profile.mjs": ("profile.mjs", b"text/javascript; charset=utf-8"),
    "/routing.mjs": ("routing.mjs", b"text/javascript; charset=utf-8"),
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


# Each branch can use its full-key/time index independently, including when both
# sessions are on the same node. Self-messages are rejected at admission.
_PROFILE_HISTORY = """
    WITH history AS (
        SELECT seq, status, expires, 'sent' AS direction, json_extract(data,'$.recipient') AS partner,
            json_extract(data,'$.kind') AS kind, json_extract(data,'$.created') AS created
        FROM messages WHERE json_extract(data,'$.sender')=:key
        UNION ALL
        SELECT seq, status, expires, 'received', json_extract(data,'$.sender'),
            json_extract(data,'$.kind'), json_extract(data,'$.created')
        FROM messages WHERE json_extract(data,'$.recipient')=:key
    )
"""


def _profile_contacts(db, params):
    # Limit by creation time before loading any bodies or looking up partners.
    latest = db.execute(_PROFILE_HISTORY + """
        , recent AS (
            SELECT seq, created, kind, status, direction, partner
            FROM history ORDER BY created DESC, seq DESC LIMIT 10
        )
        SELECT m.id, r.*, CASE WHEN m.retained=1 AND (m.terminal_at IS NULL OR m.terminal_at>=:cutoff)
                               THEN json_extract(m.data,'$.body') END AS body
        FROM recent r JOIN messages m USING(seq) ORDER BY r.created DESC, r.seq DESC
        """, params).fetchall()
    # Activity can involve someone outside the top eight. Fetch pair handles for
    # those participants in the same aggregation, keeping the response bounded.
    contact_params = dict(params)
    for i, row in enumerate(latest):
        contact_params[f"peer{i}"] = row["partner"]
    marks = ",".join(f":peer{i}" for i in range(len(latest))) or "NULL"
    rows = db.execute(_PROFILE_HISTORY + f"""
        , pairs AS (
            SELECT partner, COUNT(*) AS count, MIN(seq) AS first_seq FROM history GROUP BY partner
        ), ranked AS (
            SELECT *, row_number() OVER (ORDER BY count DESC, partner) AS rank FROM pairs
        )
        SELECT r.*, m.id AS conversation, json_extract(s.data,'$.name') AS name
        FROM ranked r JOIN messages m ON m.seq=r.first_seq LEFT JOIN sessions s ON s.key=r.partner
        WHERE r.rank<=8 OR r.partner IN ({marks}) ORDER BY r.rank
        """, contact_params)
    partners, by_key = [], {}
    for row in rows:
        partner = {"session": _participant(row["partner"], row["name"]), "count": row["count"],
                   "conversation": row["conversation"]}
        by_key[row["partner"]] = partner
        if row["rank"] <= 8:
            partners.append(partner)
    recent = []
    for row in latest:
        partner = by_key[row["partner"]]
        recent.append({"id": row["id"], "created": row["created"], "direction": row["direction"],
                       "kind": row["kind"], "status": row["status"], "body": row["body"],
                       "partner": partner["session"], "conversation": partner["conversation"]})
    return partners, recent


def _profile_reply_time(db, key):
    # Scalar min() returns NULL when either argument is missing, hence the two
    # single-receipt fallbacks. Rank only valid elapsed times for an exact median.
    row = db.execute("""
        WITH replies AS (
            SELECT json_extract(r.data,'$.created') AS created,
                json_extract(a.data,'$.received_at') AS received, json_extract(a.data,'$.read_at') AS read
            FROM messages r JOIN messages a ON a.id=json_extract(r.data,'$.in_reply_to')
            WHERE json_extract(r.data,'$.sender')=:key AND json_extract(r.data,'$.kind')='reply'
              AND json_extract(a.data,'$.kind')='ask' AND json_extract(a.data,'$.recipient')=:key
        ), timings AS (
            SELECT created-coalesce(min(received,read),received,read) AS seconds FROM replies
        ), ranked AS (
            SELECT seconds, row_number() OVER (ORDER BY seconds) AS rank, count(*) OVER () AS n
            FROM timings WHERE seconds>=0
        )
        SELECT COUNT(*) AS samples,
            AVG(CASE WHEN n>=3 AND rank IN ((n+1)/2,(n+2)/2) THEN seconds END) AS median_seconds
        FROM ranked
        """, {"key": key}).fetchone()
    return dict(row)


def _session_profile(hub, key):
    address(key)
    now = time.time()
    params = {"key": key, "now": now, "cutoff": now - MESSAGE_BODY_RETENTION}
    directions = ("sent", "received")
    totals = {d: dict.fromkeys(("total", "ask", "reply", "inform"), 0) for d in directions}
    outcomes = {d: dict.fromkeys(("replied", "submitted", "expired", "failed", "uncertain", "acknowledged", "cancelled"), 0)
                for d in directions}
    open_asks = dict.fromkeys(directions, 0)
    first_seen = last_message = None
    with hub._tx(write=False) as db:
        row = db.execute("SELECT data,updated,live FROM sessions WHERE key=?", (key,)).fetchone()
        stats = db.execute(_PROFILE_HISTORY + """
            SELECT direction, kind, status, COUNT(*) AS n, MIN(created) AS first, MAX(created) AS last,
                SUM(kind='ask' AND expires>:now AND status NOT IN ('replied','expired','failed','cancelled')) AS open
            FROM history GROUP BY direction, kind, status
            """, params)
        for group in stats:
            d, n = group["direction"], group["n"]
            totals[d]["total"] += n
            totals[d][group["kind"]] += n
            if group["status"] in outcomes[d]:
                outcomes[d][group["status"]] += n
            open_asks[d] += group["open"]
            first_seen = group["first"] if first_seen is None else min(first_seen, group["first"])
            last_message = group["last"] if last_message is None else max(last_message, group["last"])
        if row is None and first_seen is None:
            return None
        presence = _session_presence(row, now) if row else {}
        online = presence.get("online", False)
        session = {**_participant(key, presence.get("name")), "online": online,
                   "status": presence.get("status", "unknown"), "status_since": presence.get("status_since") if online else None,
                   "last_seen": row["updated"] if row else last_message}
        activity = nest_view.ActivitySeries(first_seen, now)
        params["window_start"] = activity.start
        for day in db.execute(_PROFILE_HISTORY + """
                SELECT CAST(created/86400 AS INTEGER) AS day, direction, COUNT(*) AS n FROM history
                WHERE created BETWEEN :window_start AND :now GROUP BY day,direction
                """, params):
            activity.add_day(day["day"], day["direction"], day["n"])
        partners, recent = _profile_contacts(db, params)
        response_time = _profile_reply_time(db, key)
    return {"session": session, **totals, "open_asks": open_asks, "outcomes": outcomes,
            "first_seen": first_seen, "first_seen_source": "first_message" if first_seen is not None else None,
            "age_seconds": max(0, now - first_seen) if first_seen is not None else None,
            "activity": activity.rows, "activity_granularity": activity.granularity,
            "response_time": response_time, "partners": partners, "recent": recent}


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


def numeric_loopback(host):
    if not isinstance(host, str) or "%" in host:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def create_conversations_app(hub, password_hashes=None, hosts=(), *, auth_proxy=False):
    if auth_proxy == (password_hashes is not None):
        raise Error("select exactly one dashboard authentication mode")
    if password_hashes is not None:
        password_hashes = Path(password_hashes)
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
                 b"img-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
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
        if auth_proxy:
            # Uvicorn runs this listener with proxy_headers=False, so client
            # is the TCP peer, independent of all headers supplied by the proxy.
            peer = scope.get("client")
            if not isinstance(peer, (tuple, list)) or len(peer) != 2 or not numeric_loopback(peer[0]):
                await respond(403, {"error": "loopback proxy required"})
                return
        sites = [value for key, value in headers if key == b"sec-fetch-site"]
        if sites and sites not in ([b"same-origin"], [b"none"]):
            if (auth_proxy and sites == [b"cross-site"]
                    and scope.get("method") == "GET" and scope["path"] == "/"
                    and [v for k, v in headers if k == b"sec-fetch-mode"] == [b"navigate"]
                    and [v for k, v in headers if k == b"sec-fetch-dest"] == [b"document"]):
                # The proxy completed login. The landing document is a bundled
                # static file; subsequent requests for viewer data are same-origin.
                await respond(200, *assets["/"])
                return
            await respond(403, {"error": "cross-origin request refused"})
            return
        if not auth_proxy and not _authorized(headers, password_hashes):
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
                await respond(200, await asyncio.to_thread(nest_view.sessions, hub))
            elif path == "/api/nests":
                await respond(200, await asyncio.to_thread(nest_view.overview, hub))
            elif path.startswith("/api/nests/"):
                nest = await asyncio.to_thread(nest_view.detail, hub, path.removeprefix("/api/nests/"))
                if nest is None:
                    await respond(404, {"error": "nest not found"})
                else:
                    await respond(200, nest)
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
