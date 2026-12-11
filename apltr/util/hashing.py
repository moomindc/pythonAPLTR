"""Streaming MD5."""
from __future__ import annotations
import hashlib
from pathlib import Path

CHUNK = 1 << 20


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()
