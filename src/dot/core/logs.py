import json
import logging
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

EVENTS = frozenset({"startup", "hud_ready", "shutdown", "config_error", "hud_error"})


class EventFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Only known event identifiers may reach disk. Drop arguments and exceptions.
        event = (
            record.msg
            if isinstance(record.msg, str) and record.msg in EVENTS
            else "redacted"
        )
        return json.dumps(
            {
                "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "level": logging.getLevelName(record.levelno),
                "event": event,
            }
        )


def configure(directory: Path) -> logging.Logger:
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        directory / "dot.log", maxBytes=512_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(EventFormatter())
    logger = logging.getLogger("dot")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(handler)
    return logger
