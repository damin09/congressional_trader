"""Structured logging with separate trade-event channel."""
from __future__ import annotations

import json
import logging
import logging.handlers
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import LOG_DIR, config


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        for k, v in record.__dict__.items():
            if k.startswith("ctx_"):
                payload[k[4:]] = v
        return json.dumps(payload, default=str)


def _file_handler(path: Path) -> logging.Handler:
    h = logging.handlers.RotatingFileHandler(path, maxBytes=10_000_000, backupCount=5)
    h.setFormatter(JsonFormatter())
    return h


def _stream_handler() -> logging.Handler:
    h = logging.StreamHandler()
    h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    return h


_configured = False


def setup() -> None:
    global _configured
    if _configured:
        return
    level = getattr(logging, config.log_level.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(_file_handler(LOG_DIR / "app.log"))
    root.addHandler(_stream_handler())

    trade = logging.getLogger("trades")
    trade.setLevel(logging.INFO)
    trade.propagate = False
    trade.addHandler(_file_handler(LOG_DIR / "trades.log"))
    trade.addHandler(_stream_handler())

    _configured = True


def get(name: str = "app") -> logging.Logger:
    setup()
    return logging.getLogger(name)


def trade_log(event: str, **fields: Any) -> None:
    setup()
    extra = {f"ctx_{k}": v for k, v in fields.items()}
    extra["ctx_event"] = event
    logging.getLogger("trades").info(event, extra=extra)
