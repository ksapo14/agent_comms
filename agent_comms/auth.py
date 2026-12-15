import hashlib
import re
import secrets
import sqlite3
from contextvars import ContextVar

from starlette.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .db import Database, now


identity: ContextVar[str] = ContextVar("agent_identity")


class DomainError(ValueError):
    pass


def identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value):
        raise DomainError("Use a 1–64 character identifier containing letters, digits, _, . or -.")
    return value


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def provision(db: Database, agent_id: str) -> str:
    identifier(agent_id)
    token = secrets.token_urlsafe(32)
    try:
        with db.connect(write=True) as conn:
            conn.execute(
                "INSERT INTO agents(id, token_hash, name, updated_at) VALUES (?, ?, ?, ?)",
                (agent_id, digest(token), agent_id, now()),
            )
    except sqlite3.IntegrityError:
        raise DomainError("Agent ID already exists.") from None
    return token


class BearerAuth:
    def __init__(self, app, db: Database):
        self.app = app
        self.db = db

    def lookup(self, token):
        with self.db.connect() as conn:
            row = conn.execute("SELECT id FROM agents WHERE token_hash = ?", (digest(token),)).fetchone()
            return row["id"] if row else None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = [value for key, value in scope["headers"] if key == b"authorization"]
        agent_id = None
        if len(headers) == 1 and len(headers[0]) == 50:
            scheme, _, token = headers[0].decode("latin1").partition(" ")
            if scheme.lower() == "bearer":
                agent_id = await run_in_threadpool(self.lookup, token)
        if not agent_id:
            response = JSONResponse({"error": "Valid agent bearer token required."}, 401,
                                    headers={"WWW-Authenticate": "Bearer"})
            await response(scope, receive, send)
            return
        context = identity.set(agent_id)
        try:
            await self.app(scope, receive, send)
        finally:
            identity.reset(context)
