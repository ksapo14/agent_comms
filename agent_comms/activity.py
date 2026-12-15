import logging
from logging.handlers import RotatingFileHandler


def activity_path(settings):
    return settings.db.with_suffix(settings.db.suffix + ".activity.log")


class ActivityFormatter(logging.Formatter):
    def format(self, record):
        timestamp = self.formatTime(record, "%H:%M:%S")
        if record.name == "uvicorn.access" and len(record.args) == 5:
            return f"{timestamp} MCP request returned HTTP {int(record.args[4])}"
        return f"{timestamp} {record.levelname} {record.name}"


def configure_activity(settings):
    handler = RotatingFileHandler(activity_path(settings), maxBytes=65_536, backupCount=1, encoding="utf-8")
    handler.setFormatter(ActivityFormatter())
    for name in ("uvicorn.access", "uvicorn.error", "agent_comms"):
        logging.getLogger(name).addHandler(handler)


def read_activity(settings):
    try:
        with activity_path(settings).open("rb") as log:
            log.seek(max(0, log.seek(0, 2) - 2048))
            return log.read().decode("utf-8", errors="replace").splitlines()[-3:]
    except OSError:
        return []
