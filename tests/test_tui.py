import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from agent_comms.config import Settings
from agent_comms.tui import DEFAULT_LOCAL_URL, Terminal, resolve_tui_settings
import test_integration


def settings(token=None, url=DEFAULT_LOCAL_URL):
    return Settings("127.0.0.1", 8000, Path("isolated.sqlite3"), url, token, [])


class Credentials(unittest.TestCase):
    def test_explicit_token_precedes_saved_file(self):
        config = settings("a" * 43)
        with patch("agent_comms.tui.Path.read_text", side_effect=AssertionError):
            self.assertIs(resolve_tui_settings(config), config)
            with self.assertRaisesRegex(ValueError, "AGENT_COMMS_TOKEN"):
                resolve_tui_settings(settings(""))

    def test_saved_token_is_local_windows_only(self):
        with patch("agent_comms.tui.Path.read_text", side_effect=AssertionError):
            with patch("agent_comms.tui.sys.platform", "linux"):
                with self.assertRaisesRegex(ValueError, "before launching"):
                    resolve_tui_settings(settings())
            with patch("agent_comms.tui.sys.platform", "win32"):
                for url in ("https://example.invalid/mcp", "http://127.0.0.1:8001/mcp"):
                    with self.subTest(url=url), self.assertRaisesRegex(ValueError, "before launching"):
                        resolve_tui_settings(settings(url=url))

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_saved_windows_token_round_trip_and_file_errors(self):
        import win32crypt

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, LOCALAPPDATA=directory):
            path = Path(directory) / "agent_comms" / "human-admin.token"
            path.parent.mkdir()
            with self.assertRaisesRegex(ValueError, "Cannot load"):
                resolve_tui_settings(settings())
            path.write_text("invalid hex", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Cannot load"):
                resolve_tui_settings(settings())
            with patch("agent_comms.tui.Path.read_text", side_effect=PermissionError):
                with self.assertRaisesRegex(ValueError, "Cannot load"):
                    resolve_tui_settings(settings())
            dummy = "_" * 43
            blob = win32crypt.CryptProtectData(dummy.encode("utf-16-le"), None, None, None, None, 1)
            path.write_text(blob.hex(), encoding="utf-8")
            self.assertEqual(resolve_tui_settings(settings()).token, dummy)


class Polling(unittest.IsolatedAsyncioTestCase):
    async def test_transport_retry_then_auth_rejection_stops(self):
        request = httpx.Request("POST", DEFAULT_LOCAL_URL)
        denied = httpx.HTTPStatusError("Denied", request=request, response=httpx.Response(401))
        attempts = 0

        @asynccontextmanager
        async def fail(*args):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise httpx.ConnectError("Unavailable", request=request)
            raise ExceptionGroup("Client error", [denied])
            yield

        app = Terminal(settings("a" * 43))
        with (
            patch("agent_comms.tui.connect", fail),
            patch("agent_comms.tui.asyncio", sleep=AsyncMock()) as clock,
            patch.object(app, "log_activity") as activity,
        ):
            await asyncio.wait_for(app.listen(), timeout=2)
        clock.sleep.assert_awaited_once_with(5)
        self.assertEqual(attempts, 2)
        self.assertIn("Retrying", activity.call_args_list[0].args[0])
        self.assertIn("rejected the credential", activity.call_args_list[1].args[0])


class TerminalIntegration(unittest.IsolatedAsyncioTestCase):
    setUp = test_integration.ServerIntegration.setUp
    start_server = test_integration.ServerIntegration.start_server
    stop_server = staticmethod(test_integration.ServerIntegration.stop_server)
    client = test_integration.ServerIntegration.client

    async def test_reports_visible_and_quit_leaves_server_running(self):
        async with self.client("alice") as alice, self.client("bob") as bob:
            await alice.call("create_channel", channel="development")
            await bob.call("join_channel", channel="development")
            message = await alice.call("send_channel_message", channel="development", text="Integration report")
        app = Terminal(settings(self.tokens["bob"], self.url))
        async with app.run_test(size=(140, 30)) as pilot:
            for _ in range(40):
                if app.cursor >= message["message_id"]:
                    break
                await pilot.pause(.25)
            self.assertEqual(app.cursor, message["message_id"])
            self.assertIn("alice", str(app.query_one("#agents").render()))
            self.assertIn("development", str(app.query_one("#channels").render()))
            self.assertIn("Integration report", " ".join(line.text for line in app.query_one("#messages").lines))
            app.query_one("#command").value = "/quit"
            await pilot.press("enter")
        async with self.client("bob") as bob:
            agents = await bob.call("list_agents")
        self.assertIn("bob", {agent["id"] for agent in agents})
