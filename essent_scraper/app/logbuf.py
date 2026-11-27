"""Logging with a small in-memory ring buffer that the ingress UI can read."""

from __future__ import annotations

import logging
from collections import deque

BUFFER: deque[str] = deque(maxlen=600)


class BufferHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:  # pragma: no cover
        try:
            BUFFER.append(self.format(record))
        except Exception:  # noqa: BLE001 - logging must never raise
            pass


def setup(level: str = "info") -> None:
    numeric = getattr(logging, str(level).upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(numeric)

    if not any(isinstance(h, BufferHandler) for h in root.handlers):
        buffer_handler = BufferHandler()
        buffer_handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
        )
        root.addHandler(buffer_handler)

    if not any(type(h) is logging.StreamHandler for h in root.handlers):
        stream = logging.StreamHandler()
        stream.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        )
        root.addHandler(stream)

    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
