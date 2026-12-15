import os
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    db: Path
    url: str
    token: str | None
    allowed_hosts: list[str]


def load_settings() -> Settings:
    path = Path(os.getenv("AGENT_COMMS_CONFIG", "config.toml"))
    data = tomllib.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    home = Path(os.getenv("LOCALAPPDATA") or os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
    host = os.getenv("AGENT_COMMS_HOST", data.get("host", "127.0.0.1"))
    port = int(os.getenv("AGENT_COMMS_PORT", data.get("port", 8000)))
    db = Path(os.getenv("AGENT_COMMS_DB", data.get("db", home / "agent_comms/mail.sqlite3")))
    hosts = os.getenv("AGENT_COMMS_ALLOWED_HOSTS")
    return Settings(
        host, port, db.expanduser(),
        os.getenv("AGENT_COMMS_URL", data.get("url", f"http://127.0.0.1:{port}/mcp")),
        os.getenv("AGENT_COMMS_TOKEN"),
        [entry.strip() for entry in hosts.split(",") if entry.strip()]
        if hosts is not None else data.get("allowed_hosts", []),
    )
