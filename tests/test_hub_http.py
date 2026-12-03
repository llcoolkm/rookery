import asyncio
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import quote, urlencode
import uuid

from rookery import nest_view
from rookery.conversations import _participant, _session_profile, _thread_page, _transcript, create_conversations_app
from rookery.core import Error
from rookery.hub import Hub, MAX_REQUEST, MESSAGE_BODY_RETENTION, authenticate_hash_file, create_app
from rookery.hub_http import listener, serve, snapshot_once


class HttpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.hub = Hub(self.root / 'hub.sqlite3')
        self.addCleanup(self.hub.close)
        self.token = 'private-authorization-material-1234567890'
        self.tokens = self.root / 'tokens.json'
        self.tokens.write_text(json.dumps({'server': hashlib.sha256(self.token.encode()).hexdigest()}))
        self.tokens.chmod(0o600)
        self.app = create_app(self.hub, self.tokens)
        self.internal = create_app(self.hub, self.tokens, internal=True)

    async def request(self, value=None, *, raw=None, token=None, auth=True, duplicate=False, path='/v2/rpc', method='POST', app=None, query=b'', extra_headers=(), client=None):
        headers = [(b'authorization', ('Bearer ' + (token or self.token)).encode())] if auth else []
        if duplicate:
            headers += headers
        scope = dict(type='http', method=method, path=path, headers=headers + list(extra_headers), query_string=query)
        if client is not None:
            scope['client'] = client
        body = raw if raw is not None else json.dumps(value or {}).encode()
        received, output = False, []
        async def receive():
            nonlocal received
            if received:
                return {'type': 'http.disconnect'}
            received = True
            return {'type': 'http.request', 'body': body}
        async def send(event):
            output.append(event)
        await (app or self.app)(scope, receive, send)
        self.response_headers = dict(output[0]['headers'])
        return output[0]['status'], output[1]['body']

    async def test_authentication_and_errors_do_not_expose_credentials_or_content(self):
        for options in ({'auth': False}, {'token': 'other-secret-credential-1234567890123456'}, {'duplicate': True}):
            status, body = await self.request({'op': 'list'}, **options)
            self.assertEqual(status, 401)
            self.assertNotIn(self.token.encode(), body)
        status, body = await self.request({'op': 'send', 'data': {'body': 'sensitive prompt'}})
        self.assertEqual(status, 400)
        self.assertNotIn(b'sensitive prompt', body)

    async def test_rookery_refusal_text_is_returned(self):
        status, body = await self.request({'op': 'sync', 'data': {'wait': 99}})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)['error'], 'invalid sync wait')

    async def test_malformed_and_oversized_json_is_rejected(self):
        for raw in (b'[]', b'{malformed', b'{"op":"list","data":NaN}', b'{"op":"sync","data":[]}'):
            status, _ = await self.request(raw=raw)
            self.assertEqual(status, 400)
        self.assertEqual((await self.request(raw=b'x' * (MAX_REQUEST + 1)))[0], 413)

    async def test_internal_observability_does_not_expose_public_rpc(self):
        for path in ('/healthz', '/readyz', '/metrics', '/graph'):
            self.assertEqual((await self.request(path=path, method='GET'))[0], 404)
            status, body = await self.request(path=path, method='GET', app=self.internal, auth=False)
            self.assertEqual(status, 200)
            if path == '/metrics':
                for family in (b'rookery_hub_messages{state=', b'rookery_hub_oldest_dispatching_age_seconds',
                               b'rookery_hub_db_bytes', b'rookery_hub_snapshot_last_success_timestamp_seconds',
                               b'rookery_hub_requests_total{method=', b'rookery_hub_request_duration_seconds_bucket'):
                    self.assertIn(family, body)
        self.assertEqual((await self.request({'op': 'list'}, app=self.internal))[0], 404)

    async def test_conversations_are_private_read_only_and_keep_reply_context(self):
        password = 'separate-viewer-password-material-1234567890'
        hashes = self.root / 'viewer.json'
        hashes.write_text(json.dumps({'viewer': hashlib.sha256(password.encode()).hexdigest()}))
        hashes.chmod(0o600)
        app = create_conversations_app(self.hub, hashes)
        host = (b'host', b'127.0.0.1:8789')
        credential = (b'authorization', b'Basic ' + base64.b64encode(f'viewer:{password}'.encode()))
        path = '/api/conversations'
        for existing in (self.app, self.internal):
            self.assertEqual((await self.request(app=existing, path=path, method='GET'))[0], 404)
        for visitor in ((), (credential, credential)):
            self.assertEqual((await self.request(app=app, auth=False, path=path, method='GET',
                                                extra_headers=(host, *visitor)))[0], 401)
        self.assertEqual((await self.request(app=app, path=path, method='GET', extra_headers=(host,)))[0], 401)

        async def viewer(path, *, method='GET', query=b''):
            status, body = await self.request(app=app, auth=False, path=path, method=method,
                                              extra_headers=(host, credential), query=query)
            return status, body

        self.assertEqual((await self.request(app=app, auth=False, path=path, method='GET',
                                            extra_headers=((b'host', b'external.example'), credential)))[0], 400)
        self.assertEqual((await viewer(path, method='POST'))[0], 405)
        self.assertEqual((await viewer('/'))[0], 200)
        self.assertEqual((await viewer(path, query=b'status=bogus'))[0], 400)
        first = str(uuid.uuid4())
        second = str(uuid.uuid4())
        for node, provider, sid, name in [('server', 'codex', first, 'reviewer'), ('laptop', 'claude', second, 'worker')]:
            self.hub.call(node, 'publish', {'sessions': [{'id': sid, 'provider': provider, 'status': 'idle', 'name': name}]})
            self.hub.call(node, 'enroll', {'target': f'{node}/{provider}:{sid}', 'alias': 'legacy-name'})
        sender, recipient = f'server/codex:{first}', f'laptop/claude:{second}'
        ask_id, reply_id = str(uuid.uuid4()), str(uuid.uuid4())
        self.hub.call('server', 'send', {'actor': sender, 'to': recipient, 'body': 'Private ask', 'id': ask_id})
        self.hub.call('laptop', 'reply', {'actor': recipient, 'message_id': ask_id, 'body': 'Private reply', 'id': reply_id})
        other_id = str(uuid.uuid4())
        self.hub.call('laptop', 'publish', {'sessions': [
            {'id': second, 'provider': 'claude', 'status': 'idle', 'name': 'worker'},
            {'id': other_id, 'provider': 'claude', 'status': 'idle', 'name': 'worker'},
        ]})
        other_key = f'laptop/claude:{other_id}'
        self.hub.call('laptop', 'enroll', {'target': other_key})
        with patch('rookery.conversations.PAGE_SIZE', 1):
            self.hub.call('server', 'send', {'actor': sender, 'to': other_key, 'body': 'Separate ask', 'id': str(uuid.uuid4())})
            first_page = json.loads((await viewer(path))[1])
            second_page = json.loads((await viewer(path, query=f"before={first_page['next_before']}".encode()))[1])
            self.assertEqual([thread['id'] for thread in second_page['threads']], [ask_id])
            self.assertIsNone(second_page['next_before'])
        status, body = await viewer(path, query=b'host=lap&agent=Reviewer&status=pending')
        self.assertEqual(status, 200)
        self.assertEqual([thread['count'] for thread in json.loads(body)['threads']], [1, 2])
        threads = json.loads(body)['threads']
        self.assertEqual([t['preview'] for t in threads], ['Separate ask', 'Private reply'])
        self.assertNotIn(b'Private ask', body)
        self.assertEqual([t['unread'] for t in threads], [1, 1])
        self.assertEqual([t['open_asks'] for t in threads], [1, 0])
        self.assertEqual(json.loads((await viewer(path, query=b'q=PRIVATE+ASK&provider=claude&node=laptop'))[1])
                         ['threads'], [threads[1]])
        self.assertEqual(json.loads((await viewer(path, query=b'open_asks=1&q=reviewer'))[1])['threads'], [threads[0]])
        for query in (b'node=lap', b'provider=agy', b'q=absent', b'open_asks=1&q=private'):
            self.assertEqual(json.loads((await viewer(path, query=query))[1])['threads'], [])
        for query in (b'open_asks=bad', b'provider=garbage', b'node=%2F'):
            self.assertEqual((await viewer(path, query=query))[0], 400)
        self.assertEqual(json.loads((await viewer(path, query=b'agent=unknown'))[1])['threads'], [])

        detail = f'{path}/{ask_id}'
        messages = json.loads((await viewer(detail))[1])['messages']
        self.assertEqual([message['id'] for message in messages], [ask_id, reply_id])
        self.assertEqual(messages[1]['in_reply_to'], ask_id)
        self.assertEqual(messages[0]['sender']['name'], 'reviewer')
        self.assertEqual(messages[0]['sender']['provider'], 'codex')
        self.assertEqual(messages[0]['recipient']['provider'], 'claude')
        self.assertGreater(messages[0]['expires'], messages[0]['created'])
        self.assertEqual(messages[0]['body'], 'Private ask')
        self.hub.call('server', 'ack', {'actor': sender, 'message_id': reply_id})
        self.assertEqual(json.loads((await viewer(path, query=b'q=Private'))[1])['threads'][0]['unread'], 0)
        with patch('rookery.conversations.time.time', return_value=messages[1]['created'] + MESSAGE_BODY_RETENTION + 1):
            self.assertEqual(json.loads((await viewer(path, query=b'q=Private'))[1])['threads'], [])
            self.assertEqual(json.loads((await viewer(path, query=b'open_asks=1'))[1])['threads'], [])
            self.assertIsNone(json.loads((await viewer(path))[1])['threads'][1]['preview'])
            self.assertIsNone(json.loads((await viewer(detail))[1])['messages'][0]['body'])
        self.assertEqual((await viewer(f'{path}/{uuid.uuid4()}'))[0], 404)

    def test_pair_groups_independent_chains_in_both_directions(self):
        target_ids = [str(uuid.uuid4()) for _ in range(3)]
        sessions = [{'id': sid, 'provider': 'codex', 'status': 'idle', 'name': 'Same name'} for sid in target_ids]
        keys = ['server/codex:' + sid for sid in target_ids]
        a, b, c = keys
        self.hub.call('server', 'publish', {'sessions': sessions})
        for key in keys:
            self.hub.call('server', 'enroll', {'target': key})

        def send(sender, recipient, body, kind='ask'):
            return self.hub.call('server', 'send', {'actor': sender, 'to': recipient, 'kind': kind,
                                                     'id': str(uuid.uuid4()), 'body': body})['id']

        first = send(a, b, 'First independent ask')
        other = send(a, c, 'Other session with the same name')
        second = send(a, b, 'Second independent ask')
        third = send(b, a, 'Incoming information', 'inform')
        self.hub.call('server', 'ack', {'actor': a, 'message_id': third})
        # Change the visible name of A and disconnect B. The exact keys survive.
        self.hub.call('server', 'publish', {'sessions': [{**sessions[0], 'name': 'Renamed'}, sessions[2]]})
        with patch('rookery.conversations.PAGE_SIZE', 1):
            page = _thread_page(self.hub, b'')
            group, = page['threads']
            self.assertEqual(group['id'], first)
            self.assertEqual(group['count'], 3)
            self.assertEqual((group['unread'], group['open_asks']), (2, 2))
            self.assertEqual((group['status'], group['preview']), ('acknowledged', 'Incoming information'))
            self.assertEqual(group['recipient']['name'], 'Renamed')
            older = _thread_page(self.hub, f"before={page['next_before']}".encode())
            self.assertEqual([row['id'] for row in older['threads']], [other])
            self.assertIsNone(older['next_before'])
        matched = _thread_page(self.hub, b'q=first+independent&open_asks=1&status=acknowledged')
        self.assertEqual(matched['threads'], [group])
        for deep_link in (first, second, third):
            transcript = _transcript(self.hub, deep_link)['messages']
            self.assertEqual([message['id'] for message in transcript], [first, second, third])
            self.assertEqual([message['conversation'] for message in transcript], [first, second, third])
            self.assertEqual([message['kind'] for message in transcript], ['ask', 'ask', 'inform'])

    def test_thread_counts_follow_delivery_and_unicode_search_respects_retention(self):
        sender_id, recipient_id = str(uuid.uuid4()), str(uuid.uuid4())
        sender, recipient = 'server/codex:' + sender_id, 'server/claude:' + recipient_id
        self.hub.call('server', 'publish', {'sessions': [
            {'id': sender_id, 'provider': 'codex', 'status': 'idle', 'name': 'Ärende'},
            {'id': recipient_id, 'provider': 'claude', 'status': 'idle', 'name': 'Reviewer'},
        ]})
        for key in (sender, recipient):
            self.hub.call('server', 'enroll', {'target': key})

        def threads(**filters):
            query = urlencode(filters).encode('ascii')
            return {t['id']: t for t in _thread_page(self.hub, query)['threads']}

        pair_id = None
        open_asks = 0
        for outcome in ('submitted', 'failed', 'uncertain', 'expired'):
            with self.subTest(outcome=outcome):
                mid = str(uuid.uuid4())
                msg = self.hub.call('server', 'send', {'actor': sender, 'to': recipient,
                    'id': mid, 'ttl': 60, 'body': 'Straße ' + outcome})
                pair_id = pair_id or mid
                self.assertEqual(threads()[pair_id]['unread'], 1)
                if outcome == 'expired':
                    with patch('rookery.hub.time.time', return_value=msg['expires'] + 1):
                        self.hub.maintain()
                else:
                    delivery = self.hub.call('server', 'claim', {'message_id': mid})['delivery']
                    self.assertEqual(threads()[pair_id]['unread'], 1)
                    self.hub.call('server', 'result', {'message_id': mid, 'claim_id': delivery['claim_id'],
                                                       'status': outcome})
                thread = threads(q='STRASSE ' + outcome)[pair_id]
                self.assertEqual(thread['status'], outcome)
                self.assertEqual(thread['unread'], 0)
                open_asks += int(outcome in ('submitted', 'uncertain'))
                self.assertEqual(thread['open_asks'], open_asks)
                self.assertIn(pair_id, threads(agent='ärende'))
                self.assertIn(pair_id, threads(q='ärende'))

        with patch('rookery.conversations.time.time', return_value=msg['expires'] + MESSAGE_BODY_RETENTION + 2):
            self.assertEqual(threads(q='STRASSE'), {})
            self.assertTrue(all(t['preview'] is None for t in threads(q='ärende').values()))

    def test_participant_badge_uses_provider_from_full_session_key(self):
        for provider in ('claude', 'codex', 'agy', 'extension'):
            key = f'host/{provider}:{uuid.uuid4()}'
            row = _participant(key, 'Shared name')
            self.assertEqual(row['id'], key)
            self.assertEqual(row['provider'], provider if provider != 'extension' else None)

    async def test_theme_assets_require_viewer_and_use_local_image_policy(self):
        hashes = self.root / 'viewer.json'
        hashes.write_text(json.dumps({'viewer': hashlib.sha256(self.token.encode()).hexdigest()}))
        hashes.chmod(0o600)
        app = create_conversations_app(self.hub, hashes)
        host = (b'host', b'localhost')
        auth = (b'authorization', b'Basic ' + base64.b64encode(f'viewer:{self.token}'.encode()))
        for path, mime, magic in [
            ('/themes/themes.js', b'text/javascript; charset=utf-8', b'//'),
            ('/calls.mjs', b'text/javascript; charset=utf-8', b'export'),
            ('/calls/CREDITS.md', b'text/plain; charset=utf-8', b'#'),
            *[(f'/calls/{species}.ogg', b'audio/ogg', b'OggS')
              for species in ('rook', 'raven', 'crow', 'jackdaw', 'magpie', 'jay', 'chough', 'nutcracker')],
            ('/portraits.mjs', b'text/javascript; charset=utf-8', b'import'),
            ('/themes/badges/claude.svg', b'image/svg+xml', b'<svg'),
            ('/themes/corvids-vibrant/128/rook.webp', b'image/webp', b'RIFF'),
            ('/themes/emblems/64/unknown.webp', b'image/webp', b'RIFF'),
            *[(f'/themes/{theme}/{size}/nest-{variant}.webp', b'image/webp', b'RIFF')
              for theme in ('corvids-vibrant', 'corvids-photo') for size in (64, 128)
              for variant in ('oak', 'pine', 'birch', 'elm', 'beech', 'chimney', 'ivy', 'poplar')],
        ]:
            with self.subTest(path=path):
                self.assertEqual((await self.request(app=app, path=path, method='GET', auth=False,
                                                     extra_headers=(host,)))[0], 401)
                status, body = await self.request(app=app, path=path, method='GET', auth=False,
                                                  extra_headers=(host, auth))
                self.assertEqual(status, 200)
                self.assertTrue(body.startswith(magic))
                self.assertEqual(self.response_headers[b'content-type'], mime)
                self.assertIn(b"media-src 'self';", self.response_headers[b'content-security-policy'])
                self.assertIn(b"img-src 'self';", self.response_headers[b'content-security-policy'])
        for path in ('/calls/hub.ogg', '/calls/../hub.py', '/themes/corvids/64/rook.webp', '/themes/fruit/128/cherry.png', '/themes/../hub.py'):
            self.assertEqual((await self.request(app=app, path=path, method='GET', auth=False,
                                                 extra_headers=(host, auth)))[0], 404)

    async def test_graph_validation_and_api_counter_exclude_diagnostics(self):
        for path in ('/graph', '/metrics', '/healthz'):
            self.assertEqual((await self.request(path=path, method='GET', app=self.internal, auth=False))[0], 200)
        self.assertEqual(self.hub.api_request_counts, {})
        self.assertEqual((await self.request(path='/graph', method='GET', app=self.internal, query=b'interval=0'))[0], 400)
        self.assertEqual((await self.request(path='/graph', method='POST', app=self.internal))[0], 404)
        self.assertEqual((await self.request({'op': 'list'}))[0], 200)
        self.assertEqual(self.hub.api_request_counts, {('POST', 200): 1})
        self.assertIn('rookery_hub_api_requests_total{method="POST",code="200"} 1', self.hub.metrics())
        self.assertGreater(sum(self.hub.request_counts.values()), 1)

    async def test_conversations_answer_only_to_loopback_and_configured_hosts(self):
        hashes = self.root / 'viewer.json'
        hashes.write_text(json.dumps({'viewer': hashlib.sha256(self.token.encode()).hexdigest()}))
        hashes.chmod(0o600)
        auth = (b'authorization', b'Basic ' + base64.b64encode(f'viewer:{self.token}'.encode()))

        async def code(app, host):
            return (await self.request(app=app, auth=False, path='/sessions', method='GET',
                                       extra_headers=((b'host', host), auth)))[0]

        local = create_conversations_app(self.hub, hashes)
        proxied = create_conversations_app(self.hub, hashes, ['Dash.Example.org'])
        for host in (b'127.0.0.1:8789', b'localhost', b'[::1]:8789'):
            self.assertEqual(await code(local, host), 200)
            self.assertEqual(await code(proxied, host), 200)
        for host in (b'dash.example.org', b'DASH.example.org:443'):
            self.assertEqual(await code(local, host), 400)
            self.assertEqual(await code(proxied, host), 200)
        for host in (b'evil.example.org', b'dash.example.org.evil.test', b'dash.example.org:x', b'xdash.example.org'):
            self.assertEqual(await code(proxied, host), 400)

    async def test_proxy_mode_uses_only_numeric_loopback_peers_and_keeps_browser_gates(self):
        app = create_conversations_app(self.hub, hosts=["dash.example.org"], auth_proxy=True)
        host = (b"host", b"dash.example.org")
        forged = ((b"x-forwarded-for", b"127.0.0.1"), (b"forwarded", b"for=127.0.0.1"),
                  (b"x-auth-request-user", b"viewer"), (b"x-forwarded-host", b"dash.example.org"))

        async def code(peer, headers=(host,), path="/sessions", method="GET"):
            return (await self.request(app=app, auth=False, path=path, method=method,
                                       extra_headers=headers, client=peer))[0]

        for peer in [None, (), "127.0.0.1", ("localhost", 123), ("203.0.113.1", 123), ("2001:db8::1", 123)]:
            with self.subTest(peer=peer):
                self.assertEqual(await code(peer, (host, *forged)), 403)
        for peer in [("127.0.0.1", 123), ("127.0.0.2", 123), ("::1", 123)]:
            self.assertEqual(await code(peer, (host, (b"x-forwarded-for", b"203.0.113.1"))), 200)
            self.assertEqual(await code(peer, ((b"host", b"elsewhere.example.org"), *forged)), 400)
            self.assertEqual(await code(peer, (host, (b"sec-fetch-site", b"cross-site"))), 403)
            self.assertEqual(await code(peer, method="POST"), 405)
            self.assertEqual(await code(peer, path="/oauth2/callback"), 404)
        for kwargs in [{}, {"auth_proxy":True, "password_hashes":self.tokens}]:
            with self.assertRaisesRegex(Error, "exactly one"):
                create_conversations_app(self.hub, **kwargs)

    async def test_proxy_cross_site_callback_lands_only_on_static_document(self):
        app = create_conversations_app(self.hub, auth_proxy=True)
        host = (b"host", b"localhost")
        site = (b"sec-fetch-site", b"cross-site")
        mode = (b"sec-fetch-mode", b"navigate")
        dest = (b"sec-fetch-dest", b"document")
        navigation = [host, site, mode, dest]

        async def request(headers=navigation, path="/", peer="127.0.0.1", method="GET", viewer=app):
            return await self.request(app=viewer, auth=False, path=path, method=method,
                                      client=(peer, 123), extra_headers=headers)

        status, body = await request()
        self.assertEqual(status, 200)
        from rookery import conversations
        self.assertEqual(body, Path(conversations.__file__).with_name("conversations_ui").joinpath("index.html").read_bytes())
        self.assertEqual(self.response_headers[b"cache-control"], b"no-store")
        for path in ["/sessions", "/api/nests", "/api/conversations", "/app.js", "/oauth2/callback"]:
            self.assertEqual((await request(path=path))[0], 403)
        for headers in ([host, site, mode], [host, site, dest], [host, site, mode, (dest[0], b"iframe")],
                        [host, site, (mode[0], b"cors"), dest], [host, (site[0], b"same-site"), mode, dest],
                        navigation + [mode], navigation + [dest], navigation + [site]):
            self.assertEqual((await request(headers))[0], 403)
        self.assertEqual((await request(method="POST"))[0], 403)
        self.assertEqual((await request(peer="192.0.2.1"))[0], 403)
        self.assertEqual((await request([(b"host", b"example.org"), site, mode, dest]))[0], 400)
        self.assertEqual((await request(viewer=create_conversations_app(self.hub, self.tokens)))[0], 403)

    async def test_proxy_config_requires_numeric_loopback_and_one_auth_method(self):
        base = dict(listen="127.0.0.1:8787", metrics_listen="127.0.0.1:8788", conversations_host=[],
                    db=self.root / "not-created.sqlite3", tokens=self.tokens)
        for listen, proxy, hashes, error in [
            (None, True, None, "requires a conversations listener"),
            ("127.0.0.1:8789", True, self.tokens, "excludes the password"),
            ("127.0.0.1:8789", False, None, "requires a password"),
            ("localhost:8789", True, None, "numeric loopback"),
            ("0.0.0.0:8789", True, None, "numeric loopback"),
            ("[::]:8789", True, None, "numeric loopback"),
            ("192.0.2.1:8789", True, None, "numeric loopback"),
        ]:
            with self.subTest(listen=listen, proxy=proxy), self.assertRaisesRegex(Error, error):
                await serve(SimpleNamespace(**base, conversations_listen=listen, conversations_auth_proxy=proxy,
                                            conversations_password_hash_file=hashes))
        self.assertFalse(base["db"].exists())

    async def test_startup_requires_a_host_name_for_a_dashboard_beyond_loopback(self):
        digest = hashlib.sha256(self.token.encode()).hexdigest()
        hashes = self.root / 'viewer.json'
        hashes.write_text(json.dumps({'viewer': digest}))
        hashes.chmod(0o600)
        db = self.root / 'new.sqlite3'
        base = dict(listen='127.0.0.1:8787', metrics_listen='127.0.0.1:8788',
                    conversations_password_hash_file=hashes, db=db, tokens=self.tokens)
        for listen, hosts, error in [('0.0.0.0:8789', [], 'requires --conversations-host'),
                                     ('0.0.0.0:8789', ['dash.example.org:443'], 'plain DNS name'),
                                     ('127.0.0.1:8789', ['bad host'], 'plain DNS name'),
                                     ('127.0.0.1:8787', [], 'distinct port'),
                                     (None, ['dash.example.org'], 'requires the conversations listener')]:
            with self.subTest(listen=listen, hosts=hosts):
                args = SimpleNamespace(conversations_listen=listen, conversations_host=hosts, **base)
                if listen is None:
                    args.conversations_password_hash_file = None
                with self.assertRaisesRegex(Error, error):
                    await serve(args)
                self.assertFalse(db.exists())

    def _profile_sessions(self):
        rows = [{'id': str(uuid.uuid4()), 'provider': provider, 'name': 'Reviewer', 'status': 'idle'}
                for provider in ('claude', 'codex', 'agy')]
        keys = [f"server/{r['provider']}:{r['id']}" for r in rows]
        self.hub.call('server', 'publish', {'sessions': rows})
        for key in keys:
            self.hub.call('server', 'enroll', {'target': key})
        return keys

    def test_profile_counts_response_time_and_pair_links(self):
        start = time.time()
        with patch('rookery.hub.time.time', return_value=start) as clock:
            target, peer, other = self._profile_sessions()
            # One missing receipt, two host receipts and one inbox read.
            first_id = None
            for index, delay in enumerate((0, 4, 12, 8)):
                clock.return_value = start + 30 * index
                ask = self.hub.call('server', 'send', {'actor': peer, 'to': target, 'body': 'ask', 'id': str(uuid.uuid4())})
                first_id = first_id or ask['id']
                clock.return_value += 2
                if index == 1:
                    self.hub.call('server', 'read', {'actor': target, 'message_ids': [ask['id']]})
                elif index > 1:
                    if index == 3:
                        self.hub.call('server', 'read', {'actor': target, 'message_ids': [ask['id']]})
                        clock.return_value += 3
                    self.hub.call('server', 'received', {'message_id': ask['id']})
                clock.return_value += delay
                self.hub.call('server', 'reply', {'actor': target, 'message_id': ask['id'], 'body': 'reply',
                                                  'id': str(uuid.uuid4())})
                if index == 2:
                    self.assertEqual(_session_profile(self.hub, target)['response_time'],
                                     {'samples': 2, 'median_seconds': None})

            other_id = str(uuid.uuid4())
            for sender, recipient, kind, mid in [(target, other, 'ask', other_id), (peer, target, 'ask', str(uuid.uuid4())),
                                                  (peer, target, 'inform', str(uuid.uuid4()))]:
                clock.return_value += 1
                self.hub.call('server', 'send', {'actor': sender, 'to': recipient, 'kind': kind,
                                                 'id': mid, 'body': kind})
            profile = _session_profile(self.hub, target)
            self.assertEqual(profile['sent'], {'total': 5, 'reply': 4, 'ask': 1, 'inform': 0})
            self.assertEqual(profile['received'], {'total': 6, 'reply': 0, 'ask': 5, 'inform': 1})
            zero = dict.fromkeys(('replied', 'submitted', 'failed', 'expired', 'uncertain', 'acknowledged', 'cancelled'), 0)
            self.assertEqual(profile['outcomes'], {'sent': zero, 'received': {**zero, 'replied': 4}})
            self.assertEqual(profile['open_asks'], {'sent': 1, 'received': 1})
            self.assertEqual(profile['response_time'], {'samples': 3, 'median_seconds': 11})
            self.assertEqual([(p['session']['id'], p['count'], p['conversation']) for p in profile['partners']],
                             [(peer, 10, first_id), (other, 1, other_id)])
            self.assertEqual(len(profile['recent']), 10)
            latest = profile['recent'][0]
            self.assertEqual((latest['id'], latest['direction'], latest['partner']['id'], latest['conversation']),
                             (mid, 'received', peer, first_id))

            self.hub.call('server', 'publish', {'sessions': [
                {'id': target.split(':')[1], 'provider': 'claude', 'name': 'Reviewer', 'status': 'idle'}]})
            for status in ('submitted', 'failed', 'uncertain', 'expired'):
                mid = str(uuid.uuid4())
                self.hub.call('server', 'send', {'actor': peer, 'to': target, 'kind': 'inform',
                                                 'id': mid, 'body': status, 'ttl': 5})
                if status == 'expired':
                    clock.return_value += 6
                    self.hub.maintain()
                else:
                    claim = self.hub.call('server', 'claim', {'message_id': mid})['delivery']
                    self.hub.call('server', 'result', {'message_id': mid, 'claim_id': claim['claim_id'],
                                                       'status': status})
            for status in ('acknowledged', 'cancelled'):
                mid = str(uuid.uuid4())
                self.hub.call('server', 'send', {'actor': target, 'to': peer, 'kind': 'inform',
                                                 'id': mid, 'body': status})
                if status == 'acknowledged':
                    self.hub.call('server', 'ack', {'actor': peer, 'message_id': mid})
                else:
                    self.hub.call('server', 'reconcile', {'message_id': mid, 'action': 'cancel'})
            self.assertEqual(_session_profile(self.hub, target)['outcomes'],
                             {'sent': {**zero, 'acknowledged': 1, 'cancelled': 1},
                              'received': {**zero, 'replied': 4, 'submitted': 1, 'failed': 1,
                                           'uncertain': 1, 'expired': 1}})

    def test_rook_and_nest_chart_switch_after_thirty_days_and_bound_iso_weeks(self):
        monday = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)  # First week of ISO year 2027.
        first = (monday - timedelta(days=30)).timestamp()
        with patch("rookery.hub.time.time", return_value=first) as clock:
            target, peer, _ = self._profile_sessions()
            def send(sender, recipient):
                mid = str(uuid.uuid4())
                self.hub.call("server", "send", {"actor": sender, "to": recipient, "id": mid, "body": "sample"})
                return mid

            oldest = send(target, peer)
            boundary = send(target, peer)
            newest = send(peer, target)
            clock.return_value = monday.timestamp()
            with self.hub._tx() as db:
                db.execute("UPDATE messages SET data=json_set(data,'$.created',?) WHERE id=?", (clock.return_value, newest))

            def charts():
                return [_session_profile(self.hub, target), nest_view.detail(self.hub, "server")]

            for chart in charts():
                self.assertEqual(chart["activity_granularity"], "day")
                self.assertEqual(chart["activity"][0]["day"], "2026-12-05")
                self.assertEqual(chart["activity"][-1]["day"], "2027-01-04")
            clock.return_value += 1
            for chart in charts():
                self.assertEqual(chart["activity_granularity"], "calendar")
                self.assertEqual(len(chart["activity"]), 176)
                self.assertEqual([row["day"] for row in chart["activity"][-2:]], ["2027-01-03", "2027-01-04"])
            cutoff = monday.replace(hour=0) - timedelta(weeks=25)
            # Age the two synthetic rows without aging out their helper identity.
            with self.hub._tx() as db:
                for mid, at in [(oldest, cutoff.timestamp() - 1), (boundary, cutoff.timestamp())]:
                    db.execute("UPDATE messages SET data=json_set(data,'$.created',?) WHERE id=?", (at, mid))
            rook, nest = charts()
            for chart in (rook, nest):
                self.assertEqual(chart["activity"][0]["day"], cutoff.date().isoformat())
            self.assertEqual([(sum(r["sent"] for r in c["activity"]), sum(r["received"] for r in c["activity"]))
                              for c in (rook, nest)], [(1, 1), (2, 2)])
            self.assertEqual((rook["activity"][0]["sent"], rook["activity"][-1]["received"]), (1, 1))

    def test_profile_partner_cap_preserves_recent_pair_links(self):
        rows = [{'id': str(uuid.uuid4()), 'provider': 'codex', 'status': 'idle'} for _ in range(11)]
        self.hub.call('server', 'publish', {'sessions': rows})
        keys = sorted('server/codex:' + row['id'] for row in rows)
        for key in keys:
            self.hub.call('server', 'enroll', {'target': key})
        target, *peers = keys
        handles = {}
        for peer in peers:
            msg = self.hub.call('server', 'send', {'actor': target, 'to': peer,
                                                   'id': str(uuid.uuid4()), 'body': 'first'})
            handles[peer] = msg['id']
        self.hub.call('server', 'send', {'actor': peers[-1], 'to': target,
                                         'id': str(uuid.uuid4()), 'body': 'newest'})
        profile = _session_profile(self.hub, target)
        self.assertEqual([p['session']['id'] for p in profile['partners']], [peers[-1], *peers[:7]])
        self.assertEqual(len(profile['recent']), 10)
        self.assertEqual(profile['recent'][0]['body'], 'newest')
        for message in profile['recent']:
            self.assertEqual(message['conversation'], handles[message['partner']['id']])

    @unittest.skipUnless(importlib.util.find_spec('uvicorn'), 'requires the hub extra')
    async def test_profile_encoded_key_through_http_server(self):
        import uvicorn
        key, _, _ = self._profile_sessions()
        hashes = self.root / 'viewer.json'
        hashes.write_text(json.dumps({'viewer': hashlib.sha256(self.token.encode()).hexdigest()}))
        hashes.chmod(0o600)
        app = create_conversations_app(self.hub, hashes)
        server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error', http='h11', ws='none'))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            task = asyncio.create_task(server.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(5):
                    while not server.started:
                        if task.done():
                            await task
                            self.fail('server exited before startup')
                        await asyncio.sleep(.01)
                    reader, writer = await asyncio.open_connection(*sock.getsockname())
                    try:
                        credential = base64.b64encode(f'viewer:{self.token}'.encode()).decode()
                        writer.write((f"GET /api/sessions/{quote(key, safe='')} HTTP/1.0\r\n"
                                      f"Host: localhost\r\nAuthorization: Basic {credential}\r\n\r\n").encode())
                        await writer.drain()
                        head, body = (await reader.read()).split(b'\r\n\r\n', 1)
                        self.assertIn(b' 200 ', head.splitlines()[0])
                        self.assertEqual(json.loads(body)['session']['id'], key)
                    finally:
                        writer.close()
                        await writer.wait_closed()
            finally:
                server.should_exit = True
                await task

    async def test_profile_auth_unknown_retention_and_activity_window(self):
        hashes = self.root / 'viewer.json'
        hashes.write_text(json.dumps({'viewer': hashlib.sha256(self.token.encode()).hexdigest()}))
        hashes.chmod(0o600)
        app = create_conversations_app(self.hub, hashes)
        host = (b'host', b'localhost')
        auth = (b'authorization', b'Basic ' + base64.b64encode(f'viewer:{self.token}'.encode()))

        async def profile(key, *headers):
            status, body = await self.request(app=app, path='/api/sessions/' + key, method='GET',
                                              auth=False, extra_headers=(host, *headers))
            return status, json.loads(body)

        first = datetime(2026, 6, 1, 23, 59, tzinfo=timezone.utc).timestamp()
        with patch('rookery.hub.time.time', return_value=first) as clock:
            target, peer, empty = self._profile_sessions()
            self.assertEqual((await profile(target))[0], 401)
            self.assertEqual((await profile(target, auth, (b'sec-fetch-site', b'cross-site')))[0], 403)
            self.assertEqual((await profile('server/codex:' + str(uuid.uuid4()), auth))[0], 404)
            self.assertEqual((await profile('server/not-an-address', auth))[0], 400)
            status, info = await profile(empty, auth)
            self.assertEqual(status, 200)
            self.assertIsNone(info['first_seen'])
            self.assertIsNone(info['first_seen_source'])
            self.assertIsNone(info['age_seconds'])
            self.assertEqual(info['activity'], [])
            self.assertEqual(info['session']['last_seen'], first)
            self.assertTrue(info['session']['online'])
            self.assertEqual(info['session']['id'], empty)

            msg_id = str(uuid.uuid4())
            self.hub.call('server', 'send', {'actor': target, 'to': peer, 'id': msg_id, 'body': 'retained ask'})
            self.hub.call('server', 'ack', {'actor': peer, 'message_id': msg_id})
            clock.return_value += 2 * 86400
            self.hub.call('server', 'send', {'actor': peer, 'to': target, 'id': str(uuid.uuid4()), 'body': 'new ask'})
            status, info = await profile(target, auth)
            self.assertEqual(status, 200)
            self.assertEqual(info['activity'], [{'day': '2026-06-01', 'sent': 1, 'received': 0},
                                               {'day': '2026-06-02', 'sent': 0, 'received': 0},
                                               {'day': '2026-06-03', 'sent': 0, 'received': 1}])
            self.assertEqual(info['first_seen'], first)
            self.assertEqual(info['first_seen_source'], 'first_message')
            self.assertEqual(info['age_seconds'], 2 * 86400)
            self.assertEqual(info['recent'][-1]['body'], 'retained ask')

            clock.return_value += 92 * 86400
            status, info = await profile(target, auth)
            self.assertEqual(status, 200)
            self.assertEqual(info['activity_granularity'], 'calendar')
            self.assertEqual(len(info['activity']), 176 + datetime.fromtimestamp(clock.return_value, timezone.utc).weekday())
            self.assertEqual(sum(row['sent'] for row in info['activity']), 1)
            self.assertEqual(sum(row['received'] for row in info['activity']), 1)
            self.assertIsNone(info['recent'][-1]['body'])  # cutoff applies before maintenance
            self.assertFalse(info['session']['online'])
            self.hub.maintain()
            status, archived = await profile(target, auth)
            self.assertEqual(status, 200)  # directory row gone, history still known
            self.assertEqual(archived['session']['last_seen'], first + 2 * 86400)
            self.assertIsNone(archived['session']['status_since'])
            self.assertEqual(archived['first_seen'], first)
            self.assertEqual((await profile(empty, auth))[0], 404)

    async def test_sessions_requires_viewer_and_includes_unenrolled_remote_and_offline_rows(self):
        hashes = self.root / 'viewer.json'
        hashes.write_text(json.dumps({'viewer': hashlib.sha256(self.token.encode()).hexdigest()}))
        hashes.chmod(0o600)
        app = create_conversations_app(self.hub, hashes)
        host = (b'host', b'127.0.0.1:8789')
        auth = (b'authorization', b'Basic ' + base64.b64encode(f'viewer:{self.token}'.encode()))
        for listener, code in ((app, 401), (self.app, 404), (self.internal, 404)):
            status, _ = await self.request(app=listener, path='/sessions', method='GET', extra_headers=(host,))
            self.assertEqual(status, code)

        claude, codex = str(uuid.uuid4()), str(uuid.uuid4())
        stamp = time.time()
        with patch('rookery.hub.time.time', return_value=stamp):
            self.hub.call('server', 'publish', {'sessions': [{
                'id': claude, 'provider': 'claude', 'status': 'waiting', 'waiting_for': 'permission',
                'tmux': 'work:2', 'cwd': '/home/km/project', 'pid': 42,
            }]})
        self.hub.call('server02', 'publish', {'sessions': [{'id': codex, 'provider': 'codex', 'status': 'busy'}]})
        offline_stamp = self.hub.call('server02', 'list')['sessions'][0]['status_since']
        self.hub.call('server02', 'publish', {'sessions': []})
        self.assertEqual([row['id'] for row in self.hub.call('server02', 'list')['sessions']], [codex])
        for site in (b'cross-site', b'same-site', b'unexpected'):
            status, _ = await self.request(app=app, path='/sessions', method='GET', auth=False,
                                           extra_headers=(host, auth, (b'sec-fetch-site', site)))
            self.assertEqual(status, 403)
        for site in (b'none', b'same-origin'):
            status, body = await self.request(app=app, path='/sessions', method='GET', auth=False,
                                              extra_headers=(host, auth, (b'sec-fetch-site', site)))
            self.assertEqual(status, 200)
            self.assertEqual(self.response_headers[b'cross-origin-resource-policy'], b'same-origin')
            self.assertEqual(self.response_headers[b'cross-origin-opener-policy'], b'same-origin')
        payload = json.loads(body)
        self.assertEqual({row['node'] for row in payload['nodes']}, {'server', 'server02'})
        self.assertEqual(payload['sessions'], [
            {'node': 'server', 'id': claude, 'provider': 'claude', 'name': claude, 'status': 'waiting', 'online': True,
             'waiting_for': 'permission', 'tmux': 'work:2', 'cwd': '/home/km/project', 'status_since': stamp},
            {'node': 'server02', 'id': codex, 'provider': 'codex', 'name': codex, 'status': 'unknown', 'online': False,
             'status_since': offline_stamp},
        ])

    async def test_nest_endpoints_count_retained_messages_and_require_viewer(self):
        hashes = self.root / 'viewer.json'
        hashes.write_text(json.dumps({'viewer': hashlib.sha256(self.token.encode()).hexdigest()}))
        hashes.chmod(0o600)
        app = create_conversations_app(self.hub, hashes)
        host = (b'host', b'localhost')
        auth = (b'authorization', b'Basic ' + base64.b64encode(f'viewer:{self.token}'.encode()))

        async def get(path, *headers):
            status, body = await self.request(app=app, path=path, method='GET', auth=False,
                                              extra_headers=(host, *headers))
            return status, json.loads(body)

        for path in ('/api/nests', '/api/nests/server'):
            self.assertEqual((await get(path))[0], 401)
            self.assertEqual((await get(path, auth, (b'sec-fetch-site', b'cross-site')))[0], 403)
        self.assertEqual((await get('/api/nests/never-seen', auth))[0], 404)
        self.assertEqual((await get('/api/nests/invalid/node', auth))[0], 400)
        actor, peer, _ = self._profile_sessions()
        sid = str(uuid.uuid4())
        remote = 'remote/codex:' + sid
        self.hub.call('remote', 'publish', {'sessions': [{'provider': 'codex', 'id': sid, 'status': 'idle'}]})
        self.hub.call('remote', 'enroll', {'target': remote})
        self.hub.call('empty', 'publish', {'sessions': [], 'helper_version': '1.2.3', 'platform': 'linux'})
        self.assertEqual((await get('/sessions', auth))[1]['latest_caw'], 0)
        for sender, recipient in ((actor, peer), (actor, remote), (remote, actor)):
            self.hub.call(sender.partition('/')[0], 'send',
                          {'actor': sender, 'to': recipient, 'id': str(uuid.uuid4()), 'body': 'private content'})
        self.assertEqual((await get('/sessions', auth))[1]['latest_caw'], 3)
        status, overview = await get('/api/nests', auth)
        self.assertEqual(status, 200)
        nodes = {row['node']: row for row in overview['nodes']}
        self.assertEqual({node: row['caws_7d'] for node, row in nodes.items()}, {'server': 3, 'remote': 2, 'empty': 0})
        self.assertTrue(nodes['empty']['connected'])
        self.assertEqual(nodes['empty']['online_rooks'], 0)
        self.assertEqual(nodes['empty']['helper_version'], '1.2.3')
        self.assertEqual(nodes['empty']['platform'], 'linux')
        status, detail = await get('/api/nests/server', auth)
        self.assertEqual(status, 200)
        self.assertEqual((detail['sent'], detail['received']), (2, 2))
        self.assertEqual(len(detail['rooks']), 3)
        self.assertEqual(detail['activity_granularity'], 'day')
        self.assertEqual(len(detail['activity']), 1)
        self.assertEqual(sum(row['sent'] for row in detail['activity']), 2)
        self.assertEqual(sum(row['received'] for row in detail['activity']), 2)
        self.assertEqual(detail['partners'], [{'node': 'remote', 'sent': 1, 'received': 1, 'count': 2, 'available': True}])
        self.assertNotIn('private content', json.dumps(detail))
        with self.hub._tx() as db:
            db.execute("DELETE FROM nodes WHERE node='remote'")
        self.assertEqual((await get('/api/nests/remote', auth))[0], 404)
        self.assertFalse((await get('/api/nests/server', auth))[1]['partners'][0]['available'])

    async def test_publish_with_skewed_helper_timestamp_keeps_presence_and_delivery(self):
        stamp = time.time()
        sender, target = (str(uuid.uuid4()) for _ in range(2))
        rows = [{'id': sender, 'provider': 'codex', 'status': 'idle'},
                {'id': target, 'provider': 'claude', 'status': 'idle', 'status_since': stamp + 600}]
        with patch('rookery.hub.time.time', return_value=stamp):
            status, data = await self.request({'op': 'publish', 'data': {'sessions': rows}})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data)['result'], {'published': 2, 'invalid_metadata': 1})
            for row in rows:
                key = f"server/{row['provider']}:{row['id']}"
                self.hub.call('server', 'enroll', {'target': key})
            outgoing = {'actor': f'server/codex:{sender}', 'to': f'server/claude:{target}',
                        'id': str(uuid.uuid4()), 'body': 'delivery remains eligible'}
            self.assertEqual((await self.request({'op': 'send', 'data': outgoing}))[0], 200)

        with patch('rookery.hub.time.time', return_value=stamp + 61):
            rows[1]['status_since'] += 61
            self.assertEqual((await self.request({'op': 'publish', 'data': {'sessions': rows}}))[0], 200)
            status, data = await self.request({'op': 'list'})
            self.assertEqual(status, 200)
            sessions = {row['id']: row for row in json.loads(data)['result']['sessions']}
            self.assertTrue(sessions[target]['online'])
            self.assertEqual(sessions[target]['status_since'], stamp)
            status, data = await self.request({'op': 'claim'})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data)['result']['delivery']['message']['id'], outgoing['id'])

    async def test_startup_rejects_unusable_viewer_hash_file_before_opening_db(self):
        digest = hashlib.sha256(self.token.encode()).hexdigest()
        hashes = self.root / 'viewer.json'
        db = self.root / 'new.sqlite3'
        args = SimpleNamespace(listen='127.0.0.1:8787', metrics_listen='127.0.0.1:8788',
                               conversations_listen='127.0.0.1:8789', conversations_password_hash_file=hashes,
                               db=db, tokens=self.tokens)
        for value, mode, error in [(None, 0o600, 'is missing'), ('{bad', 0o600, 'not valid JSON'),
                                   (json.dumps({'server': digest}), 0o600, 'no viewer entry'),
                                   (json.dumps({'viewer': digest, 'server': digest}), 0o600, 'duplicate viewer hash'),
                                   (json.dumps({'viewer': 'malformed'}), 0o600, 'must map valid names to SHA-256 hashes'),
                                   (json.dumps({'viewer': digest}), 0o666, 'safe mode and owner')]:
            with self.subTest(value=value, mode=mode):
                if value is not None:
                    hashes.write_text(value)
                    hashes.chmod(mode)
                with self.assertRaisesRegex(Error, f'conversations password hash file .*{error}'):
                    await serve(args)
                self.assertFalse(db.exists())

    async def test_longpoll_yields_to_publication_and_returns_incremental_directory_event(self):
        cursor = self.hub.call('server', 'sync')['cursor']
        waiting = asyncio.create_task(self.request({'op': 'sync', 'data': {'cursor': cursor, 'wait': 1}}))
        await asyncio.sleep(.01)
        sid = str(uuid.uuid4())
        status, _ = await self.request({'op': 'publish', 'data': {'sessions': [{'provider': 'codex', 'id': sid, 'status': 'idle'}]}})
        self.assertEqual(status, 200)
        status, body = await waiting
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['result']['events'][0]['type'], 'directory')

    async def test_credential_revocation_also_stops_pending_longpoll(self):
        cursor = self.hub.call('server', 'sync')['cursor']
        waiting = asyncio.create_task(self.request({'op': 'sync', 'data': {'cursor': cursor, 'wait': .15}}))
        await asyncio.sleep(.01)
        self.tokens.write_text('{}')
        self.assertEqual((await waiting)[0], 401)

    async def test_root_owned_projected_hash_file_and_private_user_file(self):
        projected = self.root / 'projected-token-hashes'
        projected.symlink_to(self.tokens)
        self.assertEqual(authenticate_hash_file(projected, 'Bearer ' + self.token), 'server')
        fake = SimpleNamespace(st_mode=stat.S_IFREG | 0o440, st_uid=0, st_size=self.tokens.stat().st_size)
        with patch.object(Path, 'stat', return_value=fake):
            self.assertEqual(authenticate_hash_file(projected, 'Bearer ' + self.token), 'server')
        for mode, owner in ((0o460, 0), (0o606, os.getuid()), (0o600, 999999)):
            fake = SimpleNamespace(st_mode=stat.S_IFREG | mode, st_uid=owner, st_size=100)
            with patch.object(Path, 'stat', return_value=fake):
                self.assertIsNone(authenticate_hash_file(projected, 'Bearer ' + self.token))

    async def test_admission_quota_is_retryable_429_not_false_acceptance(self):
        self.hub.pending_limit = 1
        local = []
        for provider in ('codex', 'claude'):
            session = {'provider': provider, 'id': str(uuid.uuid4()), 'status': 'idle'}
            local.append(session)
        self.hub.call('server', 'publish', {'sessions': local})
        for session in local:
            self.hub.call('server', 'enroll', {'target': f'server/{session["provider"]}:{session["id"]}'})
        data = {'actor': f'server/codex:{local[0]["id"]}', 'to': f'server/claude:{local[1]["id"]}', 'body': 'Hello', 'id': str(uuid.uuid4())}
        self.assertEqual((await self.request({'op': 'send', 'data': data}))[0], 200)
        status, body = await self.request({'op': 'send', 'data': {**data, 'id': str(uuid.uuid4())}})
        self.assertEqual(status, 429)
        self.assertTrue(json.loads(body)['retryable'])
        self.assertEqual(len(self.hub.call('server', 'status')['messages']), 1)


class ListenerTests(unittest.TestCase):
    def test_bounded_explicit_listener_address(self):
        self.assertEqual(listener('127.0.0.1:8787'), ('127.0.0.1', 8787))
        self.assertEqual(listener('[::1]:8788'), ('::1', 8788))
        for value in ('localhost', 'user:secret@example.org:8787', '127.0.0.1:8787/path'):
            with self.subTest(value=value), self.assertRaises(Exception):
                listener(value)


class SnapshotRotationTests(unittest.TestCase):
    def test_rotation_counts_inflight_copy_and_space_refusal_preserves_completed_snapshots(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            for stamp in (1, 2, 3):
                (directory / f'hub-{stamp}.sqlite3').write_text('completed')
            class FakeHub:
                def stats(self):
                    return {'database_bytes': 100}
                def backup(self, destination):
                    assert len(list(directory.glob('hub-*.sqlite3'))) == 2
                    destination.write_text('new completed')
                    return {'snapshot': str(destination)}
            with patch('rookery.hub_http.shutil.disk_usage', return_value=SimpleNamespace(free=100_000_000)):
                snapshot_once(FakeHub(), directory)
            self.assertEqual(len(list(directory.glob('hub-*.sqlite3'))), 3)
            with patch('rookery.hub_http.shutil.disk_usage', return_value=SimpleNamespace(free=1)):
                with self.assertRaises(Exception):
                    snapshot_once(FakeHub(), directory)
            self.assertEqual(len(list(directory.glob('hub-*.sqlite3'))), 2)
