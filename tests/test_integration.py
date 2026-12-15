import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import httpx

from agent_comms.client import ToolCallError, connect


TOOLS = set("""
register_agent list_agents get_agent_status update_status send_message
broadcast_message get_messages get_unread_messages acknowledge_message
create_channel join_channel send_channel_message get_channel_history
publish_event subscribe_to_event list_channels
""".split())


class ServerIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory())
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/mcp"
        self.env = {
            **os.environ,
            "AGENT_COMMS_DB": str(Path(work) / "test.sqlite3"),
            "AGENT_COMMS_CONFIG": str(Path(work) / "absent.toml"),
            "AGENT_COMMS_HOST": "127.0.0.1",
            "AGENT_COMMS_PORT": str(port),
        }
        self.tokens = {
            name: subprocess.check_output(
                [sys.executable, "-m", "agent_comms", "provision", name],
                env=self.env, text=True, timeout=30,
            ).strip()
            for name in ("alice", "bob", "eve")
        }
        self.log = Path(work) / "server.log"
        self.start_server()

    def start_server(self):
        # The Windows venv launcher can leave its Python child running if the
        # launcher is terminated. EOF lets the interpreter exit directly.
        launch = (
            "import os, runpy, sys, threading; "
            "threading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start(); "
            "sys.argv = ['agent_comms', 'serve']; "
            "runpy.run_module('agent_comms', run_name='__main__')"
        )
        with self.log.open("ab") as log:
            self.server = subprocess.Popen(
                [sys.executable, "-c", launch],
                env=self.env, stdin=subprocess.PIPE, stdout=log, stderr=log,
            )
        self.addCleanup(self.stop_server, self.server)
        deadline = time.monotonic() + 30
        with httpx.Client(timeout=1, trust_env=False) as http:
            while time.monotonic() < deadline and self.server.poll() is None:
                try:
                    if http.get(self.url).status_code == 401:
                        return
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
        self.fail(self.log.read_text(errors="replace"))

    @staticmethod
    def stop_server(server):
        server.stdin.close()
        if server.poll() is None:
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)

    def client(self, name):
        return connect(self.url, self.tokens[name])

    async def test_authentication_identity_and_private_history(self):
        async with httpx.AsyncClient(trust_env=False) as http:
            for headers in ({}, {"Authorization": "Bearer invalid"}):
                self.assertEqual((await http.post(self.url, headers=headers)).status_code, 401)
        self.assertEqual(len(set(self.tokens.values())), 3)
        async with self.client("alice") as alice, self.client("bob") as bob, self.client("eve") as eve:
            discovery = await alice.session.list_tools()
            self.assertEqual({tool.name for tool in discovery.tools}, TOOLS)
            self.assertTrue(all(tool.description for tool in discovery.tools))
            profiles = await asyncio.gather(
                alice.call("register_agent", name="Alice", capabilities=["review"]),
                bob.call("register_agent", name="Bob"),
            )
            self.assertEqual([profile["id"] for profile in profiles], ["alice", "bob"])
            self.assertEqual(profiles[0]["capabilities"], ["review"])
            await bob.call("update_status", status="working")
            self.assertEqual((await alice.call("get_agent_status", agent_id="bob"))["status"], "working")
            sent = await asyncio.gather(
                alice.call("send_message", recipient_id="bob", text="Question"),
                bob.call("send_message", recipient_id="alice", text="Answer"),
            )
            self.assertEqual({m["sender"] for m in await bob.call("get_messages", peer_id="alice")},
                             {"alice", "bob"})
            self.assertEqual(await eve.call("get_messages", peer_id="alice"), [])
            self.assertEqual(await eve.call("get_unread_messages"), [])
            with self.assertRaises(ToolCallError):
                await eve.call("acknowledge_message", message_id=sent[0]["message_id"])

    async def test_offline_delivery_across_restart_and_acknowledgment(self):
        async with self.client("alice") as alice:
            self.assertEqual((await alice.call("get_agent_status", agent_id="bob"))["status"], "offline")
            sent = await alice.call("send_message", recipient_id="bob", text="Review",
                                    payload={"paths": ["README.md"]})
        self.stop_server(self.server)
        self.start_server()
        async with self.client("bob") as bob:
            unread, = await bob.call("get_unread_messages")
            self.assertEqual(unread["id"], sent["message_id"])
            self.assertEqual(unread["payload"], {"paths": ["README.md"]})
            self.assertEqual(unread["text"], "Review")
            ack = await bob.call("acknowledge_message", message_id=unread["id"])
            self.assertEqual(await bob.call("acknowledge_message", message_id=unread["id"]), ack)
            self.assertEqual(await bob.call("get_unread_messages"), [])
        async with self.client("alice") as alice:
            history, = await alice.call("get_messages", peer_id="bob")
            self.assertEqual(history["deliveries"], [{"agent_id": "bob", "ack_at": ack["ack_at"]}])

    async def test_channels_broadcasts_and_exact_event_subscriptions(self):
        async with self.client("alice") as alice, self.client("bob") as bob, self.client("eve") as eve:
            await alice.call("create_channel", channel="development")
            with self.assertRaises(ToolCallError):
                await eve.call("get_channel_history", channel="development")
            with self.assertRaises(ToolCallError):
                await eve.call("send_channel_message", channel="development", text="Denied")
            await bob.call("join_channel", channel="development")
            channel = await alice.call("send_channel_message", channel="development", text="Channel")
            self.assertEqual(channel["delivery_count"], 1)
            messages = await bob.call("get_channel_history", channel="development")
            self.assertEqual([m["id"] for m in messages], [channel["message_id"]])
            await bob.call("subscribe_to_event", event_type="review_ready")
            await eve.call("subscribe_to_event", event_type="review")
            event = await alice.call("publish_event", event_type="review_ready", payload={"pr": 42})
            self.assertEqual(event["delivery_count"], 1)
            broadcast = await alice.call("broadcast_message", text="Announcement")
            self.assertEqual(broadcast["delivery_count"], 2)
            bob_messages = await bob.call("get_unread_messages")
            self.assertEqual([m["id"] for m in bob_messages],
                             [channel["message_id"], event["message_id"], broadcast["message_id"]])
            self.assertEqual(bob_messages[1]["payload"], {"pr": 42})
            self.assertEqual(bob_messages[1]["event_type"], "review_ready")
            self.assertEqual([m["id"] for m in await eve.call("get_unread_messages")],
                             [broadcast["message_id"]])

    async def test_validation_duplicate_reply_depth_and_rate_limit(self):
        async with self.client("alice") as alice:
            for arguments in (
                {"recipient_id": "missing", "text": "Hello"},
                {"recipient_id": "alice", "text": "Self"},
                {"recipient_id": "bob", "text": " "},
                {"recipient_id": "bob", "text": "a" * 8193},
                {"recipient_id": "bob", "payload": {"body": "a" * 16384}},
            ):
                with self.assertRaises(ToolCallError):
                    await alice.call("send_message", **arguments)
            with self.assertRaises(ToolCallError):
                await alice.call("update_status", status="busy")
            parent = await alice.call("send_message", recipient_id="bob", text="Start")
            with self.assertRaisesRegex(ToolCallError, "Identical"):
                await alice.call("send_message", recipient_id="bob", text="Start")
            for depth in range(1, 9):
                parent = await alice.call("send_message", recipient_id="bob", text=f"Reply {depth}",
                                          reply_to=parent["message_id"])
            with self.assertRaisesRegex(ToolCallError, "Reply chain limit"):
                await alice.call("send_message", recipient_id="bob", text="Reply 9",
                                 reply_to=parent["message_id"])
            for number in range(21):
                await alice.call("broadcast_message", text=f"Broadcast {number}")
            with self.assertRaisesRegex(ToolCallError, "Send limit"):
                await alice.call("publish_event", event_type="limited", payload={})
