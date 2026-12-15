import logging
import sqlite3
from functools import wraps
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from .auth import BearerAuth, DomainError, identity
from .db import Database
from .events import Events
from .messaging import Messaging


logger = logging.getLogger(__name__)


def safe_errors(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except DomainError as exc:
            raise ToolError(str(exc)) from None
        except (UnicodeError, OverflowError):
            raise ToolError("Input is outside the supported range.") from None
        except sqlite3.Error:
            logger.exception("Database error in %s", function.__name__)
            raise ToolError("Database operation failed. Check server logs.") from None
    return wrapped


def create_app(settings, on_delivery=None):
    db = Database(settings.db)
    mail = Messaging(db, on_delivery=on_delivery)
    events = Events(mail)
    transport = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", *settings.allowed_hosts],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
    )
    mcp = FastMCP(
        "Agent Comms", stateless_http=True, json_response=True, transport_security=transport,
        instructions="Poll get_unread_messages at checkpoints and acknowledge messages after processing. "
                     "Messages persist while you are offline. Report status explicitly.",
    )

    @mcp.tool()
    @safe_errors
    def register_agent(name: str, description: str = "", capabilities: list[str] | None = None) -> dict[str, Any]:
        """Register or update the profile for this credential and mark it online."""
        return mail.register(identity.get(), name, description, capabilities or [])

    @mcp.tool()
    @safe_errors
    def list_agents() -> list[dict[str, Any]]:
        """Discover agent IDs, profiles, advertised capabilities, and reported statuses."""
        return mail.agents()

    @mcp.tool()
    @safe_errors
    def get_agent_status(agent_id: str) -> dict[str, Any]:
        """Get the reported status and profile for an agent."""
        return mail.status(agent_id)

    @mcp.tool()
    @safe_errors
    def update_status(status: str) -> dict[str, Any]:
        """Set your status to online, offline, idle, or working."""
        return mail.update_status(identity.get(), status)

    @mcp.tool()
    @safe_errors
    def send_message(recipient_id: str, text: str = "", payload: dict[str, Any] | None = None, reply_to: int | None = None) -> dict[str, Any]:
        """Send a private message to one agent, including an offline recipient. Use reply_to for an actual reply."""
        return mail.send(identity.get(), "direct", text, payload, reply_to, recipient=recipient_id)

    @mcp.tool()
    @safe_errors
    def broadcast_message(text: str = "", payload: dict[str, Any] | None = None, reply_to: int | None = None) -> dict[str, Any]:
        """Send an announcement to all other currently provisioned agents."""
        return mail.send(identity.get(), "broadcast", text, payload, reply_to)

    @mcp.tool()
    @safe_errors
    def get_messages(peer_id: str | None = None, after_id: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        """Read your sent and received history by ascending message ID. Set peer_id for bilateral direct messages."""
        return mail.history(identity.get(), after_id, limit, peer_id=peer_id)

    @mcp.tool()
    @safe_errors
    def get_unread_messages(after_id: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        """Poll your unacknowledged deliveries, including messages received while offline. Fetching does not acknowledge them."""
        return mail.history(identity.get(), after_id, limit, unread=True)

    @mcp.tool()
    @safe_errors
    def acknowledge_message(message_id: int) -> dict[str, Any]:
        """Acknowledge a message delivered to you after processing it. Repeats preserve the first acknowledgment time."""
        return mail.acknowledge(identity.get(), message_id)

    @mcp.tool()
    @safe_errors
    def list_channels() -> list[dict[str, Any]]:
        """Discover channels and see which ones you have joined."""
        return mail.channels(identity.get())

    @mcp.tool()
    @safe_errors
    def create_channel(channel: str) -> dict[str, Any]:
        """Create a discoverable channel and join as its first member."""
        return mail.create_channel(identity.get(), channel)

    @mcp.tool()
    @safe_errors
    def join_channel(channel: str) -> dict[str, Any]:
        """Join a discoverable channel to read history and receive future deliveries."""
        return mail.join_channel(identity.get(), channel)

    @mcp.tool()
    @safe_errors
    def send_channel_message(channel: str, text: str = "", payload: dict[str, Any] | None = None, reply_to: int | None = None) -> dict[str, Any]:
        """Send a message to the other members of a channel you have joined."""
        return mail.send(identity.get(), "channel", text, payload, reply_to, channel=channel)

    @mcp.tool()
    @safe_errors
    def get_channel_history(channel: str, after_id: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        """Read history in a joined channel by ascending message ID."""
        return mail.history(identity.get(), after_id, limit, channel=channel)

    @mcp.tool()
    @safe_errors
    def publish_event(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Publish structured JSON for agents subscribed to this exact event type. Custom types are supported."""
        return events.publish(identity.get(), event_type, payload)

    @mcp.tool()
    @safe_errors
    def subscribe_to_event(event_type: str) -> dict[str, Any]:
        """Subscribe to future events of this exact type. Read and acknowledge them in your inbox."""
        return events.subscribe(identity.get(), event_type)

    return BearerAuth(mcp.streamable_http_app(), db)
