"""CLI dispatch: every messaging command goes through the unified helper."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
import uuid
from unittest.mock import Mock, patch

from rookery import cli


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = str(Path(self.tmp.name) / "peer's state with spaces")
        self.b = {"provider": "codex", "id": "b", "name": "beta", "status": "idle", "pid": 20}

    def invoke(self, *args, actor="operator", stdin="", success=True):
        argv = ["rookery", "--state-dir", self.state, "--as", actor, *args]
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(sys, "stdin", io.StringIO(stdin)), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = cli.main()
        if success:
            self.assertEqual(result, 0, stderr.getvalue())
            return json.loads(stdout.getvalue())
        self.assertEqual(result, 1)
        self.assertEqual(stdout.getvalue(), "")
        return stderr.getvalue()

    def test_explicit_agy_polling_registration_is_pid_pinned(self):
        session_id = str(uuid.uuid4())
        result = self.invoke("register-polling", f"agy:{session_id}", "--pid", str(os.getpid()), "--name", "AGY test")
        self.assertEqual(result["registered"], f"agy:{session_id}")
        from rookery.polling import discover
        from rookery.local_store import Store
        self.assertEqual(discover(Store(self.state)), [{"provider": "agy", "id": session_id,
            "pid": os.getpid(), "name": "AGY test", "status": "waiting", "delivery": "polling"}])

    def test_messaging_commands_require_helper_configuration(self):
        mid = str(uuid.uuid4())
        for args in (("list",), ("enroll", "beta"), ("disable", "beta"), ("clear-alias", f"codex:{mid}"),
                     ("send", "--to", "beta", "--body", "hello"), ("reply", mid, "--body", "hi"),
                     ("ack", mid), ("inbox",), ("status",), ("doctor",), ("health",), ("wait", mid)):
            with self.subTest(args=args):
                error = self.invoke(*args, success=False)
                self.assertIn("rookery configure", error)
                self.assertNotIn("Traceback", error)
        self.assertFalse((Path(self.state) / "ledger.jsonl").exists())

    def test_list_shows_online_names_and_all_includes_offline(self):
        from rookery.client import configure
        configure(self.state, "server", "https://hub.example", "x" * 40)
        key = 'server/codex:00000000-0000-4000-8000-000000000001'
        directory = {'updated': time.time(), 'sessions': [
            {'key': key, 'name': 'Review', 'online': True},
            {'key': key[:-1] + '2', 'name': 'Build', 'online': False},
        ]}
        (Path(self.state) / 'directory.json').write_text(json.dumps(directory))
        self.assertEqual([row['display'] for row in self.invoke('list')['sessions']],
                         ['Review · server/codex · 00000000'])
        self.assertEqual([row['name'] for row in self.invoke('list', '--all')['sessions']], ['Review', 'Build'])

    def test_alias_commands_warn_even_when_helper_queues_request(self):
        client = Mock(config={'node': 'server'})
        client.enroll.return_value = client.request.return_value = {'status': 'queued_local'}
        target = 'codex:00000000-0000-4000-8000-000000000001'
        with patch('rookery.client.Client', return_value=client):
            for command in (['enroll', target, '--alias', 'old'], ['clear-alias', target]):
                with self.subTest(command=command), contextlib.redirect_stderr(io.StringIO()) as stderr:
                    result = cli.unified_run(cli.parser().parse_args(command), self.state)
                    self.assertEqual(result['status'], 'queued_local')
                    self.assertIn('deprecated', stderr.getvalue())

    def test_provider_filter_and_offline_warning_survive_cli(self):
        from rookery.client import configure
        configure(self.state, "server", "https://hub.example", "x" * 40)
        actor = 'codex:00000000-0000-4000-8000-000000000001'
        warning = 'mail waits until 2026-12-01T12:00:00Z'
        with patch('rookery.client.Client.request', return_value={'recipient_state': 'offline', 'warning': warning}) as request:
            result = self.invoke('send', '--to', 'server/' + actor, '--provider', 'codex', '--body', 'Work', actor=actor)
        self.assertEqual(request.call_args.args[1]['provider'], 'codex')
        self.assertEqual(result, {'recipient_state': 'offline', 'warning': warning})

    def test_sessions_table_uses_peers_and_watches_until_interrupted(self):
        client = Mock()
        peers = {'sessions': [
            dict(self.b, node='server', online=True),
            dict(self.b, node='server02', online=True, provider='claude', status='waiting', name='alpha\x1b',
                 waiting_for='permission', status_since=98, tmux='main:4', cwd='/tmp/work'),
            dict(self.b, node='offline-only', online=False),
        ]}
        client.peers.return_value = peers
        stdout = io.StringIO()
        args = cli.parser().parse_args(['sessions', '--watch', '5'])
        with patch('rookery.client.Client', return_value=client), patch('rookery.cli.time.time', return_value=100), \
                patch('rookery.cli.time.sleep', side_effect=[None, KeyboardInterrupt]) as sleep, contextlib.redirect_stdout(stdout):
            self.assertIsNone(cli.unified_run(args, self.state))
        output = stdout.getvalue()
        self.assertEqual(client.peers.call_count, 2)
        self.assertEqual([call.args for call in sleep.call_args_list], [(5,), (5,)])
        self.assertLess(output.index('alpha?'), output.index('beta'))
        self.assertIn('permission', output)
        self.assertIn('server02 main:4', output)
        self.assertIn('2s', output)
        self.assertNotIn('offline-only', output)

    def test_sessions_watch_recovers_and_distinguishes_connection_states(self):
        client = Mock()
        client.peers.side_effect = [OSError('temporary\x1b failure'), {'sessions': None},
                                    {'sessions': [], 'detail': 'helper has not connected yet'},
                                    {'sessions': [], 'stale': True}, {'sessions': [], 'stale': False}]
        stdout = io.StringIO()
        with patch('rookery.cli.time.sleep', side_effect=[None, None, None, None, KeyboardInterrupt]) as sleep, \
                contextlib.redirect_stdout(stdout):
            self.assertIsNone(cli.show_sessions(client, 5))
        output = stdout.getvalue()
        self.assertIn('Could not read peer sessions: temporary? failure', output)
        self.assertEqual(output.count('Could not read peer sessions:'), 2)
        self.assertIn('Helper has not connected yet.', output)
        self.assertIn('Peer data is stale.', output)
        self.assertIn('No live peer sessions.', output)
        self.assertEqual(client.peers.call_count, 5)
        self.assertEqual(sleep.call_count, 5)

    def test_sessions_one_shot_still_reports_read_error(self):
        client = Mock()
        client.peers.side_effect = OSError('cannot read snapshot')
        with self.assertRaisesRegex(OSError, 'cannot read snapshot'):
            cli.show_sessions(client, None)

    def test_configure_explains_hash_handoff_without_exposing_token(self):
        import hashlib
        token = 'synthetic-onboarding-credential-' * 2
        token_file = Path(self.tmp.name) / 'token'
        token_file.write_text(token + '\n')
        result = self.invoke('configure', '--node', 'alpha', '--url', 'https://hub.example',
                             '--token-file', str(token_file))
        self.assertEqual(result['node'], 'alpha')
        self.assertEqual(result['token_sha256'], hashlib.sha256(token.encode()).hexdigest())
        self.assertEqual(result['next_steps'],
                         'Give this hash to the hub operator; they add it with `rookery hub node add NODE HASH` '
                         '(or deploy/kubernetes/hub-node.sh for Kubernetes). Then check `rookery health`.')
        self.assertNotIn(token, json.dumps(result))

    def test_unauthorized_health_and_doctor_retain_operator_guidance(self):
        from rookery.client import configure
        from rookery.daemon import Helper, HubClient
        from rookery.core import Error
        from rookery.common import RemoteError
        import urllib.error
        configure(self.state, 'alpha', 'https://hub.example', 'x' * 32)
        helper = Helper(Path(self.state), discover=lambda: ([], {}))
        client = HubClient(helper.config)
        client.opener = Mock()
        client.opener.open.side_effect = urllib.error.HTTPError('https://hub.example', 401, '', {}, None)
        with self.assertRaises(Error) as caught:
            client.call('sync')
        self.assertNotIsInstance(caught.exception, RemoteError)
        expected = ("hub does not recognise node alpha (HTTP 401): ask the hub operator to add this node's "
                    'token hash; see docs/operations.md#adding-a-node')
        self.assertEqual(str(caught.exception), expected)
        helper.health(expected)
        for command in ('health', 'doctor'):
            result = self.invoke(command)
            self.assertFalse(result['connected'])
            self.assertEqual(result['error'], expected)

    def test_configured_commands_route_through_unified_run(self):
        from rookery.client import configure
        configure(self.state, "server", "https://hub.example", "x" * 40)
        with patch("rookery.cli.unified_run", return_value={"routed": True}) as unified:
            self.assertEqual(self.invoke("status"), {"routed": True})
        self.assertEqual(unified.call_args.args[0].command, "status")

    def test_legacy_commands_are_gone(self):
        for command in ("worker", "flush", "reconcile", "net", "nats"):
            with self.subTest(command=command), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit):
                cli.parser().parse_args([command])

    def test_partial_discovery_keeps_healthy_provider_and_reports_failure(self):
        # A temporary stand-in avoids requiring the Claude implementation while
        # exercising the real aggregation function and error reporting contract.
        from rookery import providers
        claude = types.ModuleType("rookery.claude_adapter")
        claude.discover = Mock(side_effect=OSError("native inbox unavailable"))
        with patch.dict(sys.modules, {"rookery.claude_adapter": claude}), patch("rookery.claude_adapter", claude, create=True), \
                patch("rookery.codex_adapter.discover", return_value=[self.b]):
            found, errors = providers.discover_all(only={"claude", "codex"})
        self.assertEqual(found, [self.b])
        self.assertEqual(errors, {"claude": "native inbox unavailable"})


if __name__ == "__main__":
    unittest.main()
