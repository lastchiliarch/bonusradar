from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .request_context import get_request_id

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOG_FILENAME = "bonusradar.log"


def resolve_log_path() -> Path | None:
    """Resolve the log file location from the environment.

    Supported forms, in priority order:

    1. ``LOG_FILE=/abs/path/app.log``  — explicit file path
    2. ``LOG_DIR=/var/log/bonusradar`` — directory, filename from ``LOG_FILE_NAME``
    3. neither set                     — no file logging, stdout only

    Relative paths are resolved against the project root so the service does not
    depend on the current working directory.
    """

    log_file = (os.getenv("LOG_FILE") or "").strip()
    log_dir = (os.getenv("LOG_DIR") or "").strip()
    if log_file:
        path = Path(log_file).expanduser()
    elif log_dir:
        filename = (os.getenv("LOG_FILE_NAME") or DEFAULT_LOG_FILENAME).strip() or DEFAULT_LOG_FILENAME
        path = Path(log_dir).expanduser() / filename
    else:
        return None
    return path if path.is_absolute() else (PROJECT_ROOT / path)


def mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return email
    local_part, domain = email.split("@", 1)
    if not local_part:
        return f"***@{domain}"
    return f"{local_part[0]}***@{domain}"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
            "request_id": getattr(record, "request_id", None) or get_request_id(),
            "trace_id": getattr(record, "trace_id", None, ),
            "span_id": getattr(record, "span_id", None),
        }
        for key in (
            "event",
            "path",
            "method",
            "status_code",
            "duration_ms",
            "user_id",
            "email_masked",
            "provider",
            "scene",
            "error_code",
            "exception",
            "resend_email_id",
            "svix_id",
            "webhook_type",
        ):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            if payload.get("exception") is not None:
                payload["exception_type"] = payload["exception"]
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def configure_logging() -> None:
    root_logger = logging.getLogger()
    if getattr(root_logger, "_bonusraders_configured", False):
        return
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    formatter = JsonFormatter()
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    log_path = resolve_log_path()
    if log_path is not None:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                log_path,
                maxBytes=int(os.getenv("LOG_FILE_MAX_BYTES", "10485760")),
                backupCount=int(os.getenv("LOG_FILE_BACKUP_COUNT", "5")),
                encoding="utf-8",
            )
        except OSError as error:
            # A misconfigured log path must not take the service down.
            root_logger.addHandler(handler)
            root_logger.warning(
                "log file is not writable, falling back to stdout",
                extra={"event": "logging.file.unavailable", "path": str(log_path), "error": str(error)},
            )
        else:
            file_handler.setFormatter(formatter)
            root_logger.addHandler(file_handler)
    root_logger.setLevel(level)
    for noisy_logger_name in (
        "httpx",
        "httpcore",
        "uvicorn.access",
    ):
        noisy_logger = logging.getLogger(noisy_logger_name)
        noisy_logger.setLevel(logging.WARNING)
    root_logger._bonusraders_configured = True  # type: ignore[attr-defined]


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
