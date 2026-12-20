"""Provider CLIs outside the helper's PATH: found where users install them, or reported loudly."""
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch

from rookery import claude_adapter, codex_adapter, providers
from rookery.common import ExecutableNotFound, find_executable
from rookery.daemon import Helper


def tool(directory, name):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text("#!/bin/sh\necho '[]'\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class Executables(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.empty = tempfile.mkdtemp()
        env = patch.dict(os.environ, {"HOME": str(self.home), "PATH": self.empty})
        env.start()
        self.addCleanup(env.stop)

    def test_path_wins(self):
        on_path = tool(Path(self.empty), "claude")
        tool(self.home / ".local/bin", "claude")
        self.assertEqual(find_executable("claude"), str(on_path))

    def test_user_bin_directories_are_searched_when_path_lacks_them(self):
        for directory in (".local/bin", ".claude/local", ".npm-global/bin"):
            with self.subTest(directory=directory):
                home = Path(tempfile.mkdtemp())
                expected = str(tool(home / directory, "claude"))
                with patch.dict(os.environ, {"HOME": str(home)}):
                    self.assertEqual(find_executable("claude"), expected)

    def test_missing_executable_names_what_and_where(self):
        with self.assertRaises(ExecutableNotFound) as raised:
            find_executable("claude")
        text = str(raised.exception)
        self.assertIn("claude executable not found on PATH", text)
        self.assertIn(self.empty, text)
        self.assertIn("~/.local/bin", text)
        self.assertEqual(raised.exception.code, "executable not found")

    def test_claude_discovery_uses_user_bin(self):
        tool(self.home / ".local/bin", "claude")
        self.assertEqual(claude_adapter.discover(), [])

    def test_discovery_error_carries_publishable_code(self):
        with patch.object(providers.get("codex"), "discover", return_value=[]), \
             patch.object(providers.get("agy"), "discover", return_value=[]):
            sessions, errors = providers.discover_all(only={"claude", "codex"})
        self.assertEqual(sessions, [])
        self.assertIn("claude executable not found", errors["claude"])
        self.assertEqual(errors["claude"].code, "executable not found")

    def test_other_discovery_failures_stay_generic(self):
        with patch.object(providers.get("claude"), "discover", side_effect=OSError("socket refused")):
            _, errors = providers.discover_all(only={"claude"})
        self.assertEqual(errors["claude"], "socket refused")
        self.assertEqual(errors["claude"].code, "discovery unavailable")

    def test_codex_delivery_holds_when_cli_is_missing(self):
        session = {"provider": "codex", "id": "019b0000-0000-7000-8000-000000000000"}
        thread = {"id": session["id"], "status": {"type": "idle"}}
        proxy = Mock()
        proxy.__enter__ = Mock(return_value=proxy)
        proxy.__exit__ = Mock(return_value=False)
        proxy.call = Mock(return_value={"thread": thread})
        with patch.object(codex_adapter, "Proxy", return_value=proxy), \
             patch.object(codex_adapter, "normalize", return_value={"id": session["id"], "status": "idle"}), \
             patch.object(codex_adapter, "is_subagent", return_value=False):
            result = codex_adapter.submit(session, "hello")
        self.assertEqual(result["status"], "held")
        self.assertIn("codex executable not found", result["detail"])
        self.assertIn("no submission attempted", result["detail"])


class HelperReporting(unittest.TestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp())
        (self.state / "config.json").write_text(json.dumps(
            {"node": "alpha", "url": "https://hub.invalid", "token": "x" * 43}))
        (self.state / "config.json").chmod(0o600)
        self.hub = Mock()
        self.hub.call = Mock(return_value={})
        missing = providers.DiscoveryError(ExecutableNotFound("claude executable not found on PATH"))
        self.results = [([], {"claude": missing}), ([], {"claude": missing}), ([], {})]
        self.helper = Helper(self.state, client=self.hub, discover=lambda: self.results.pop(0))

    def publish(self):
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            self.helper.publish()
        payload = next(data for op, data in (c.args for c in self.hub.call.call_args_list) if op == "publish")
        self.hub.call.reset_mock()
        return payload, [json.loads(line) for line in log.getvalue().splitlines() if '"discovery"' in line]

    def test_publishes_code_and_logs_start_and_clear_once(self):
        payload, events = self.publish()
        self.assertEqual(payload["errors"], {"claude": "executable not found"})
        self.assertEqual(events, [{"event": "discovery", "provider": "claude",
                                   "error": "claude executable not found on PATH"}])
        payload, events = self.publish()
        self.assertEqual(events, [])
        payload, events = self.publish()
        self.assertEqual(payload["errors"], {})
        self.assertEqual(events, [{"event": "discovery", "provider": "claude", "error": None}])


if __name__ == "__main__":
    unittest.main()
