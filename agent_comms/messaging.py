import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone

from .auth import DomainError, identifier
from .db import now


STATUSES = {"online", "offline", "idle", "working"}
VISIBLE = "(m.sender = ? OR EXISTS (SELECT 1 FROM deliveries d WHERE d.message_id=m.id AND d.agent_id=?))"
logger = logging.getLogger(__name__)


def agent_record(row):
    record = dict(row)
    record["capabilities"] = json.loads(record["capabilities"])
    return record


class Messaging:
    def __init__(self, db, on_delivery=None):
        self.db = db
        self.on_delivery = on_delivery

    def register(self, caller, name, description, capabilities):
        if not name.strip() or len(name) > 128 or len(description) > 2048:
            raise DomainError("Name must be 1–128 characters and description at most 2048.")
        if len(capabilities) > 32 or any(not item.strip() or len(item) > 64 for item in capabilities):
            raise DomainError("Provide up to 32 capabilities of 1–64 characters each.")
        with self.db.connect(write=True) as conn:
            conn.execute(
                "UPDATE agents SET name=?, description=?, capabilities=?, status='online', updated_at=? WHERE id=?",
                (name.strip(), description, json.dumps(capabilities), now(), caller),
            )
        return self.status(caller)

    def agents(self):
        with self.db.connect() as conn:
            return [agent_record(row) for row in conn.execute(
                "SELECT id, name, description, capabilities, status, updated_at FROM agents ORDER BY id"
            )]

    def status(self, agent_id):
        identifier(agent_id)
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id, name, description, capabilities, status, updated_at FROM agents WHERE id=?",
                (agent_id,),
            ).fetchone()
        if not row:
            raise DomainError("Agent not found.")
        return agent_record(row)

    def update_status(self, caller, status):
        if status not in STATUSES:
            raise DomainError("Status must be online, offline, idle, or working.")
        with self.db.connect(write=True) as conn:
            conn.execute("UPDATE agents SET status=?, updated_at=? WHERE id=?", (status, now(), caller))
        return self.status(caller)

    def channels(self, caller):
        with self.db.connect() as conn:
            return [dict(row) for row in conn.execute("""
                SELECT c.*, EXISTS(SELECT 1 FROM members WHERE channel=c.id AND agent_id=?) AS joined
                FROM channels c ORDER BY c.id
            """, (caller,))]

    def create_channel(self, caller, channel):
        identifier(channel)
        try:
            with self.db.connect(write=True) as conn:
                conn.execute("INSERT INTO channels VALUES (?, ?, ?)", (channel, caller, now()))
                conn.execute("INSERT INTO members VALUES (?, ?)", (channel, caller))
        except sqlite3.IntegrityError:
            raise DomainError("Channel already exists.") from None
        return {"channel": channel, "joined": True}

    def join_channel(self, caller, channel):
        identifier(channel)
        with self.db.connect(write=True) as conn:
            if not conn.execute("SELECT 1 FROM channels WHERE id=?", (channel,)).fetchone():
                raise DomainError("Channel not found.")
            conn.execute("INSERT OR IGNORE INTO members VALUES (?, ?)", (channel, caller))
        return {"channel": channel, "joined": True}

    @staticmethod
    def require_member(conn, channel, caller):
        if not conn.execute("SELECT 1 FROM members WHERE channel=? AND agent_id=?",
                            (channel, caller)).fetchone():
            raise DomainError("Channel membership required.")

    def send(self, caller, kind, text="", payload=None, reply_to=None,
             recipient=None, channel=None, event_type=None, event_recipients=None):
        if len(text) > 8192 or (not text.strip() and payload is None):
            raise DomainError("Provide text of up to 8192 characters or a JSON object.")
        encoded = None
        if payload is not None:
            if not isinstance(payload, dict):
                raise DomainError("Payload must be a JSON object.")
            try:
                encoded = json.dumps(payload, allow_nan=False, sort_keys=True, separators=(",", ":"))
            except (ValueError, TypeError, RecursionError):
                raise DomainError("Payload must be finite JSON.") from None
            if len(encoded.encode()) > 16384:
                raise DomainError("Payload exceeds 16 KiB.")
        with self.db.connect(write=True) as conn:
            recipients = self.recipients(conn, caller, kind, recipient, channel, event_recipients)
            current = datetime.now(timezone.utc)
            timestamp = current.isoformat()
            minute_ago = (current - timedelta(seconds=60)).isoformat()
            recent = (current - timedelta(seconds=10)).isoformat()
            count = conn.execute("SELECT count(*) FROM messages WHERE sender=? AND created_at>=?",
                                 (caller, minute_ago)).fetchone()[0]
            if count >= 30:
                raise DomainError("Send limit exceeded. Retry after a minute.")
            duplicate = conn.execute("""
                SELECT 1 FROM messages WHERE sender=? AND created_at>=? AND kind=?
                AND recipient IS ? AND channel IS ? AND event_type IS ? AND text=? AND payload IS ?
            """, (caller, recent, kind, recipient, channel, event_type, text, encoded)).fetchone()
            if duplicate:
                raise DomainError("Identical message sent recently.")
            depth = 0
            if reply_to is not None:
                parent = conn.execute(f"SELECT depth FROM messages m WHERE id=? AND {VISIBLE}",
                                      (reply_to, caller, caller)).fetchone()
                if not parent:
                    raise DomainError("Reply target not found.")
                depth = parent["depth"] + 1
                if depth > 8:
                    raise DomainError("Reply chain limit reached.")
            message_id = conn.execute("""
                INSERT INTO messages(created_at, sender, kind, recipient, channel, event_type, text,
                                     payload, reply_to, depth)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (timestamp, caller, kind, recipient, channel, event_type, text,
                  encoded, reply_to, depth)).lastrowid
            conn.executemany("INSERT INTO deliveries(message_id, agent_id) VALUES (?, ?)",
                             [(message_id, agent_id) for agent_id in recipients])
        if self.on_delivery:
            try:
                self.on_delivery(message_id, tuple(recipients))
            except Exception:
                logger.exception("Post-commit delivery callback failed for message %s", message_id)
        return {"message_id": message_id, "created_at": timestamp, "delivery_count": len(recipients)}

    def recipients(self, conn, caller, kind, recipient, channel, event_recipients):
        if kind == "direct":
            identifier(recipient)
            if recipient == caller:
                raise DomainError("Choose a different recipient.")
            if not conn.execute("SELECT 1 FROM agents WHERE id=?", (recipient,)).fetchone():
                raise DomainError("Agent not found.")
            return [recipient]
        if kind == "channel":
            identifier(channel)
            self.require_member(conn, channel, caller)
            rows = conn.execute("SELECT agent_id FROM members WHERE channel=? AND agent_id<>?",
                                (channel, caller))
        elif kind == "broadcast":
            rows = conn.execute("SELECT id FROM agents WHERE id<>?", (caller,))
        else:
            rows = event_recipients(conn)
        return [row[0] for row in rows]

    def history(self, caller, after_id=0, limit=50, peer_id=None, unread=False, channel=None):
        if after_id < 0 or not 1 <= limit <= 100:
            raise DomainError("Use a nonnegative after_id and a limit between 1 and 100.")
        conditions = ["m.id > ?"]
        args = [after_id]
        with self.db.connect() as conn:
            if channel is not None:
                identifier(channel)
                self.require_member(conn, channel, caller)
                conditions.append("m.channel=?")
                args.append(channel)
            elif unread:
                conditions.append("EXISTS (SELECT 1 FROM deliveries d WHERE d.message_id=m.id "
                                  "AND d.agent_id=? AND d.ack_at IS NULL)")
                args.append(caller)
            else:
                conditions.append(VISIBLE)
                args.extend((caller, caller))
            if peer_id is not None:
                identifier(peer_id)
                conditions.append("m.kind='direct' AND ((m.sender=? AND m.recipient=?) "
                                  "OR (m.sender=? AND m.recipient=?))")
                args.extend((caller, peer_id, peer_id, caller))
            args.append(limit)
            rows = conn.execute(f"SELECT m.* FROM messages m WHERE {' AND '.join(conditions)} "
                                "ORDER BY m.id LIMIT ?", args).fetchall()
            messages = []
            for row in rows:
                item = dict(row)
                item["payload"] = json.loads(item["payload"]) if item["payload"] is not None else None
                item["deliveries"] = [dict(receipt) for receipt in conn.execute(
                    "SELECT agent_id, ack_at FROM deliveries WHERE message_id=? "
                    "AND (?=? OR agent_id=?) ORDER BY agent_id",
                    (row["id"], row["sender"], caller, caller),
                )]
                # A newly joined member may see channel history, but cannot learn IDs
                # of earlier private reply targets or read the target itself.
                if item["reply_to"] is not None and not conn.execute(
                    f"SELECT 1 FROM messages m WHERE id=? AND {VISIBLE}",
                    (item["reply_to"], caller, caller),
                ).fetchone():
                    item["reply_to"] = None
                    item["depth"] = None
                messages.append(item)
        return messages

    def acknowledge(self, caller, message_id):
        with self.db.connect(write=True) as conn:
            conn.execute("UPDATE deliveries SET ack_at=coalesce(ack_at, ?) WHERE message_id=? AND agent_id=?",
                         (now(), message_id, caller))
            row = conn.execute("SELECT ack_at FROM deliveries WHERE message_id=? AND agent_id=?",
                               (message_id, caller)).fetchone()
            if not row:
                raise DomainError("Delivery not found.")
            return {"message_id": message_id, "ack_at": row["ack_at"]}
