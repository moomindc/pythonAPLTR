"""
Download engine: atomic writes, MD5 verification, rate limiting, resume.

A crash can only ever leave a .part file. Nothing is overwritten; nothing but our
own .part files is ever deleted.
"""
from __future__ import annotations
import hashlib
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..api.client import AmazonPhotos
from ..auth.session import SessionExpired
from ..util.paths import ensure_dir, safe_name

PART_SUFFIX = ".apltr.part"


class RateLimiter:
    """Simple token bucket shared across worker threads."""

    def __init__(self, per_second: float):
        self.interval = 1.0 / per_second if per_second > 0 else 0.0
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        if self.interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            if self._next <= now:
                self._next = now + self.interval
                return
            delay = self._next - now
            self._next += self.interval
        time.sleep(delay)


@dataclass
class FetchResult:
    status: str  # complete | skipped | duplicate | md5_mismatch | size_mismatch | failed
    path: Path
    nbytes: int = 0
    md5: str | None = None
    error: str | None = None
    file_model: str | None = None      # set when `relocate` read one from the bytes


def fetch_one(api: AmazonPhotos, node_id: str, owner_id: str | None, dest: Path,
              expected_md5: str, expected_size: int, *, chunk: int = 1 << 20,
              verify: bool = True, limiter: RateLimiter | None = None,
              set_mtime: datetime | None = None, relocate=None,
              staging: Path | None = None) -> FetchResult:
    """
    Download one node to `dest`, atomically and verified.

    relocate: optional callable(part_path) -> (final_path, action, file_model),
    called after the bytes are verified and before they are put in place. Used for
    videos whose device folder can only be known by reading the file (Amazon's API
    has no model for video). `action` is resolve_collision's: write | skip |
    duplicate. With relocate, the .part is written to `staging` (same volume, under
    the destination root) instead of beside `dest`, so no empty _Unsorted folders
    are left behind by clips that end up filed elsewhere.
    """
    if limiter:
        limiter.wait()
    if staging is not None:
        ensure_dir(staging)
        part = staging / (safe_name(node_id) + PART_SUFFIX)
    else:
        ensure_dir(dest.parent)
        part = dest.with_name(dest.name + PART_SUFFIX)
    if part.exists():
        part.unlink()                      # no resume-within-file: simpler and safe

    h = hashlib.md5()
    got = 0
    try:
        resp = api.content_stream_by_id(node_id, owner_id)
        try:
            with open(part, "wb") as fh:
                for block in resp.iter_bytes(chunk):
                    fh.write(block)
                    h.update(block)
                    got += len(block)
                fh.flush()
                os.fsync(fh.fileno())
        finally:
            resp.close()
    except SessionExpired:
        # Not a per-file failure: every remaining file would fail the same way.
        # Propagate so `sync` stops the whole run cleanly (exit 3).
        part.unlink(missing_ok=True)
        raise
    except Exception as exc:
        # Network drop mid-stream, 404 for a node deleted since the scan, disk
        # error... Recorded as `failed`; it is not "settled", so the next run of
        # the same window retries it automatically.
        part.unlink(missing_ok=True)
        return FetchResult("failed", dest, error=f"{type(exc).__name__}: {exc}")

    digest = h.hexdigest()
    if got != expected_size:
        part.unlink(missing_ok=True)
        return FetchResult("size_mismatch", dest, got, digest,
                           f"expected {expected_size} bytes, got {got}")
    if verify and expected_md5 and digest != expected_md5:
        part.unlink(missing_ok=True)
        return FetchResult("md5_mismatch", dest, got, digest,
                           f"expected md5 {expected_md5}, got {digest}")

    file_model = None
    if relocate is not None:
        try:
            dest, action, file_model = relocate(part)
        except Exception as exc:
            part.unlink(missing_ok=True)
            return FetchResult("failed", dest, got, digest,
                               f"placing file: {type(exc).__name__}: {exc}")
        if action in ("skip", "duplicate"):
            # The verified bytes are already filed at `dest`; keep that copy.
            part.unlink(missing_ok=True)
            return FetchResult("skipped" if action == "skip" else "duplicate",
                               dest, 0, digest, None, file_model)
        ensure_dir(dest.parent)

    # Last-moment guard for "never overwrite": resolve_collision chose `dest` as
    # free, but something outside this process could have created it since.
    if dest.exists():
        part.unlink(missing_ok=True)
        return FetchResult("failed", dest, got, digest,
                           "destination appeared during download; not overwritten",
                           file_model)
    os.replace(part, dest)
    if set_mtime is not None:
        try:
            ts = set_mtime.timestamp()
            os.utime(dest, (ts, ts))       # filesystem metadata only; bytes untouched
        except OSError:
            pass
    return FetchResult("complete", dest, got, digest, None, file_model)
