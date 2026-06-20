import functools
import json
import logging
import random
import sys
import time

import requests

_RESERVED_LOG_KEYS = {
    "name",
    "msg",
    "args",
    "levelname",
    "levelno",
    "pathname",
    "filename",
    "message",
    "asctime",
    "module",
    "exc_info",
    "exc_text",
    "stack_info",
    "lineno",
    "funcName",
    "created",
    "msecs",
    "relativeCreated",
    "thread",
    "threadName",
    "processName",
    "process",
    "message",
    "taskName",
}


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON objects, including tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        log_entry = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)

        for key, value in record.__dict__.items():
            if key not in _RESERVED_LOG_KEYS:
                log_entry[key] = value

        return json.dumps(log_entry)


def get_logger(name: str) -> logging.Logger:
    """Return a logger configured with structured JSON output."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def retry_with_backoff(
    max_retries: int = 3,
    base_delay: float = 2.0,
    retryable_codes: tuple[int, ...] = (429, 500, 502, 503),
):
    """Decorator that retries a function on transient HTTP or connection errors.

    Uses exponential backoff with jitter. Respects Retry-After header for 429s.
    """

    def decorator(func):
        logger = get_logger("deployer.retry")

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)

                except requests.exceptions.RequestException as exc:
                    if attempt == max_retries:
                        raise

                    response = getattr(exc, "response", None)
                    status_code = getattr(response, "status_code", None)

                    if status_code is not None and status_code not in retryable_codes:
                        raise

                    delay = base_delay * (2**attempt)

                    if status_code == 429 and response is not None:
                        retry_after = response.headers.get("Retry-After")
                        if retry_after is not None:
                            try:
                                delay = float(retry_after)
                            except ValueError:
                                pass  # Fallback to exponential delay on date strings

                    delay += random.uniform(0, delay * 0.1)

                    error_type = "HTTP" if status_code is not None else "connection"

                    logger.warning(
                        f"Retrying due to {error_type} error",
                        extra={
                            "attempt": attempt + 1,
                            "max_retries": max_retries,
                            "status_code": status_code,
                            "delay_seconds": round(delay, 2),
                            "error": str(exc),
                        },
                    )

                    time.sleep(delay)

        return wrapper

    return decorator
