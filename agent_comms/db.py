import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS agents (
                    id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
                    capabilities TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'offline', updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS channels (
                    id TEXT PRIMARY KEY, creator TEXT NOT NULL REFERENCES agents(id),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS members (
                    channel TEXT REFERENCES channels(id), agent_id TEXT REFERENCES agents(id),
                    PRIMARY KEY (channel, agent_id)
                );
                CREATE TABLE IF NOT EXISTS subscriptions (
                    event_type TEXT, agent_id TEXT REFERENCES agents(id),
                    PRIMARY KEY (event_type, agent_id)
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
                    sender TEXT NOT NULL REFERENCES agents(id), kind TEXT NOT NULL,
                    recipient TEXT REFERENCES agents(id), channel TEXT REFERENCES channels(id),
                    event_type TEXT, text TEXT NOT NULL, payload TEXT,
                    reply_to INTEGER REFERENCES messages(id), depth INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    message_id INTEGER REFERENCES messages(id), agent_id TEXT REFERENCES agents(id),
                    ack_at TEXT, PRIMARY KEY (message_id, agent_id)
                );
                CREATE INDEX IF NOT EXISTS delivery_inbox ON deliveries(agent_id, message_id);
                CREATE INDEX IF NOT EXISTS sender_recent ON messages(sender, created_at);
                CREATE INDEX IF NOT EXISTS channel_history ON messages(channel, id);
            """)

    @contextmanager
    def connect(self, write=False):
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write:
                conn.commit()
        finally:
            conn.close()
