import asyncio
import json
import os
import re
import sys
from dataclasses import replace
from pathlib import Path

import httpx

from rich.text import Text
from textual.app import App, ComposeResult
from textual.widgets import Input, RichLog, Static

from .activity import read_activity
from .client import DEFAULT_LOCAL_URL, ToolCallError, connect


HELP = (
    "/agents · /status [agent|online|offline|idle|working] · /channels · "
    "/create CHANNEL · /join CHANNEL · /msg AGENT TEXT · /send CHANNEL TEXT · "
    "/broadcast TEXT · /history AGENT · /events · /subscribe TYPE · /ack ID · /help · /quit"
)


def resolve_tui_settings(settings):
    token = settings.token
    if token is not None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ValueError("Set AGENT_COMMS_TOKEN to a valid provisioned credential or remove it to use the saved local credential.")
        return settings
    if sys.platform != "win32" or settings.url != DEFAULT_LOCAL_URL:
        raise ValueError("Set AGENT_COMMS_TOKEN to a provisioned credential before launching the TUI.")
    try:
        import win32crypt

        path = Path(os.environ["LOCALAPPDATA"]) / "agent_comms" / "human-admin.token"
        blob = bytes.fromhex(path.read_text(encoding="utf-8-sig"))
        token = win32crypt.CryptUnprotectData(blob, None, None, None, 1)[1].decode("utf-16-le")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ValueError("Invalid saved credential.")
    except Exception:
        raise ValueError(
            "Cannot load the saved human-admin credential. Restore human-admin.token under the same Windows account or set AGENT_COMMS_TOKEN."
        ) from None
    return replace(settings, token=token)


def _authentication_rejected(exc):
    if isinstance(exc, BaseExceptionGroup):
        return any(_authentication_rejected(child) for child in exc.exceptions)
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403)


class Terminal(App):
    CSS = """
    #agents, #channels { height: auto; max-height: 3; padding: 0 1; }
    #server { height: auto; max-height: 3; padding: 0 1; }
    #messages { height: 1fr; border: solid $accent; }
    #activity { height: 7; border: solid $secondary; }
    """
    TITLE = "Agent Comms"

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.cursor = 0
        self.lock = asyncio.Lock()

    def compose(self) -> ComposeResult:
        yield Static("Agents", id="agents", markup=False)
        yield Static("Channels", id="channels", markup=False)
        yield Static("Server activity", id="server", markup=False)
        yield RichLog(id="messages", markup=False, max_lines=500, wrap=True)
        yield RichLog(id="activity", markup=False, max_lines=75, wrap=True)
        yield Input(placeholder="Type /help for commands", id="command")

    def on_mount(self):
        self.query_one(Input).focus()
        self.run_worker(self.listen(), exit_on_error=False)

    def log_activity(self, text):
        self.query_one("#activity", RichLog).write(Text(text))

    def show_message(self, item):
        where = item["channel"] or item["recipient"] or item["event_type"] or item["kind"]
        payload = "" if item["payload"] is None else " " + json.dumps(item["payload"], ensure_ascii=False)
        line = f'#{item["id"]} {item["created_at"]} {item["sender"]} → {where}  {item["text"]}{payload}'
        self.query_one("#messages", RichLog).write(Text(line))

    async def refresh_directory(self, client):
        agents = await client.call("list_agents")
        channels = await client.call("list_channels")
        self.query_one("#agents", Static).update(
            "Agents  " + " · ".join(f'{a["id"]} ({a["status"]})' for a in agents)
        )
        self.query_one("#channels", Static).update(
            "Channels  " + " · ".join(c["id"] + (" ✓" if c["joined"] else "") for c in channels)
        )

    async def listen(self):
        while True:
            try:
                async with connect(self.settings.url, self.settings.token) as client:
                    self.log_activity("Connected to the MCP server.")
                    tick = 0
                    while True:
                        async with self.lock:
                            if tick % 5 == 0:
                                await self.refresh_directory(client)
                            activity = read_activity(self.settings)
                            self.query_one("#server", Static).update(chr(10).join(activity) or "Server activity log is local to the server.")
                            rows = await client.call("get_messages", after_id=self.cursor, limit=100)
                            for item in rows:
                                self.show_message(item)
                                self.cursor = item["id"]
                            tick += 1
                        await asyncio.sleep(0 if len(rows) == 100 else 2)
            except Exception as exc:
                if _authentication_rejected(exc):
                    self.log_activity("Server rejected the credential. Check AGENT_COMMS_TOKEN or the saved admin credential, then restart the TUI.")
                    return
                self.log_activity("Could not poll the server. Check that the configured MCP server is running. Retrying in 5 seconds.")
                await asyncio.sleep(5)

    def on_input_submitted(self, event: Input.Submitted):
        event.input.value = ""
        self.run_worker(self.command(event.value), exit_on_error=False)

    async def command(self, entered):
        verb, _, argument = entered.strip().partition(" ")
        if verb == "/quit":
            self.exit()
            return
        if verb == "/help":
            self.log_activity(HELP)
            return
        try:
            async with self.lock, connect(self.settings.url, self.settings.token) as client:
                await self.dispatch(client, verb, argument.strip())
        except Exception as exc:
            leaf = exc
            while isinstance(leaf, BaseExceptionGroup):
                leaf = leaf.exceptions[0]
            details = str(leaf) if isinstance(leaf, (ToolCallError, ValueError)) else type(leaf).__name__
            self.log_activity(f"Command failed: {details}")

    async def dispatch(self, client, verb, argument):
        if verb in {"/agents", "/channels"} or (verb == "/status" and not argument):
            await self.refresh_directory(client)
        elif verb == "/status":
            name = "update_status" if argument in {"online", "offline", "idle", "working"} else "get_agent_status"
            key = "status" if name == "update_status" else "agent_id"
            profile = await client.call(name, **{key: argument})
            self.log_activity(f'{profile["id"]} is {profile["status"]}.')
            await self.refresh_directory(client)
        elif verb in {"/create", "/join"}:
            await client.call("create_channel" if verb == "/create" else "join_channel", channel=argument)
            await self.refresh_directory(client)
        elif verb in {"/msg", "/send"}:
            target, _, body = argument.partition(" ")
            name, key = ("send_message", "recipient_id") if verb == "/msg" else ("send_channel_message", "channel")
            result = await client.call(name, **{key: target, "text": body})
            self.log_activity(f'Server stored message #{result["message_id"]}.')
        elif verb == "/broadcast":
            result = await client.call("broadcast_message", text=argument)
            self.log_activity(f'Server stored broadcast #{result["message_id"]}.')
        elif verb in {"/history", "/events"}:
            if verb == "/history" and not argument:
                raise ValueError("Use /history AGENT.")
            cursor = 0
            while True:
                filters = {"peer_id": argument} if verb == "/history" else {}
                rows = await client.call("get_messages", after_id=cursor, limit=100, **filters)
                for item in rows:
                    if verb == "/history" or (item["kind"] == "event" and item["deliveries"]):
                        target = item["event_type"] or item["recipient"]
                        self.log_activity(f'#{item["id"]} {item["created_at"]} {item["sender"]} → {target} '
                                          f'{item["text"]} {json.dumps(item["payload"], ensure_ascii=False)}')
                if len(rows) < 100:
                    break
                cursor = rows[-1]["id"]
        elif verb == "/subscribe":
            await client.call("subscribe_to_event", event_type=argument)
            self.log_activity(f"Subscribed to {argument}.")
        elif verb == "/ack":
            await client.call("acknowledge_message", message_id=int(argument))
            self.log_activity(f"Acknowledged #{argument}.")
        else:
            self.log_activity("Unknown command. Type /help.")
