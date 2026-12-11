"""Destination path construction and collision policy."""
from __future__ import annotations
import threading
from datetime import datetime
from pathlib import Path
from typing import Iterator

from ..config import Config
from ..util.paths import is_within, safe_name

MAX_SUFFIX = 1000


def dest_path(cfg: Config, model_folder: str | None, capture_local: datetime,
              filename: str, *, is_motion: bool = False) -> Path:
    """
    {root}/{model|_Unsorted}/{YYYY}/{YYYY-MM-DD}/{name}

    With lightroom.motion_subfolder set, a Live Photo motion component goes one
    level deeper so a Lightroom import of the date folder sees only stills.
    """
    top = model_folder or cfg.destination.unsorted_folder
    parts = [cfg.destination.root, safe_name(top)]
    if cfg.destination.year_level:
        parts.append(f"{capture_local.year:04d}")
    parts.append(capture_local.strftime(cfg.destination.date_folder_format))
    if is_motion and cfg.lightroom.motion_subfolder:
        parts.append(safe_name(cfg.lightroom.motion_subfolder))
    parts.append(safe_name(filename))
    path = Path(*parts)
    # Every component above is sanitised, so this cannot fire on Amazon data; it is
    # here so a future change cannot quietly write outside the destination root.
    if not is_within(path, cfg.destination.root):
        raise ValueError(f"refusing to write outside destination root: {path}")
    return path


class PathClaims:
    """
    Reservations for destination paths within one run, shared across workers.

    `resolve_collision` is a check-then-act against the filesystem: two workers
    filing byte-identical nodes -- Amazon can list one Live Photo motion asset
    under two ids -- would both see a free path and race to write the same file.
    A claim is taken before the write, so the second worker learns the first one
    owns that file and is recorded as a duplicate instead of fighting over it.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_path: dict[str, tuple[str, str]] = {}

    @staticmethod
    def _key(path: Path) -> str:
        return str(path).casefold()        # NTFS and APFS are case-insensitive

    def claim(self, path: Path, node_id: str, md5: str) -> tuple[str, str] | None:
        """
        Reserve `path` for `node_id`. Returns None on success (or if this node
        already holds it), otherwise the (node_id, md5) of the holder.
        """
        key = self._key(path)
        with self._lock:
            cur = self._by_path.get(key)
            if cur is None or cur[0] == node_id:
                self._by_path[key] = (node_id, md5)
                return None
            return cur

    def owner(self, path: Path) -> str | None:
        with self._lock:
            cur = self._by_path.get(self._key(path))
        return cur[0] if cur else None


def _candidates(path: Path) -> Iterator[Path]:
    yield path
    stem, dot, ext = path.name.rpartition(".")
    base = stem if dot else path.name
    suffix = f".{ext}" if dot else ""
    for n in range(2, MAX_SUFFIX):
        yield path.with_name(f"{base} (apltr-{n}){suffix}")


def _is_ours(path: Path, expected_size: int, expected_md5: str, md5_of) -> bool:
    try:
        return path.stat().st_size == expected_size and md5_of(path) == expected_md5
    except OSError:
        return False


def resolve_collision(path: Path, expected_md5: str, expected_size: int, md5_of,
                      *, claims: PathClaims | None = None,
                      node_id: str = "") -> tuple[Path, str]:
    """
    Returns (path_to_use, action), where action is:

      write      -- the path is free and reserved for this node
      skip       -- the file is already there with our size and MD5
      duplicate  -- another node in this run owns that exact file; these are the
                    same bytes under two Amazon ids, so there is nothing to write

    Never overwrites. An existing file that is not ours gets a suffix.
    """
    for cand in _candidates(path):
        if cand.exists():
            if not _is_ours(cand, expected_size, expected_md5, md5_of):
                continue                   # someone else's file -> next name
            if claims and claims.claim(cand, node_id, expected_md5):
                return cand, "duplicate"   # a sibling node already accounted for it
            return cand, "skip"
        if claims:
            held = claims.claim(cand, node_id, expected_md5)
            if held:
                if held[1] == expected_md5:
                    return cand, "duplicate"
                continue                   # different bytes, same name -> next name
        return cand, "write"
    raise RuntimeError(f"could not find a free filename for {path}")
