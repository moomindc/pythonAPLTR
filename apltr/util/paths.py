"""Path safety: Windows long paths, illegal characters, synced-folder guard."""
from __future__ import annotations
import os
import re
import shutil
import sys
from pathlib import Path

# Path separators are included: names come from Amazon, and a name such as
# "..\\..\\x.jpg" or "a/b.jpg" must never become a directory component.
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SYNCED = ("onedrive", "dropbox", "google drive", "icloud drive", "box sync")
# Windows device names: "NUL.jpg" or "con.heic" can open a device, not a file.
_RESERVED = {"CON", "PRN", "AUX", "NUL",
             *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_name(name: str) -> str:
    """
    One safe path COMPONENT. Replaces characters Windows forbids and path
    separators with "_", defuses device names, and never returns "." or "..".
    Extension and case are otherwise preserved, so ordinary names pass unchanged.
    """
    cleaned = _ILLEGAL.sub("_", name).rstrip(" .")
    if not cleaned or set(cleaned) <= {"."}:
        return "_unnamed"
    if cleaned.split(".", 1)[0].upper() in _RESERVED:
        cleaned = "_" + cleaned
    return cleaned


def is_within(child: Path, root: Path) -> bool:
    """True if `child` resolves to a location inside `root`."""
    try:
        child.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def long_path(p: Path) -> str:
    """Windows refuses >260-char paths unless prefixed. No-op elsewhere."""
    s = str(p.resolve())
    if sys.platform == "win32" and len(s) > 255 and not s.startswith("\\?\\"):
        return "\\?\\" + s
    return s


def is_synced(root: Path) -> str | None:
    """Return the offending folder name if root sits inside a cloud-sync tree."""
    low = str(root.resolve()).lower()
    for marker in _SYNCED:
        if marker in low:
            return marker
    return None


def free_bytes(root: Path) -> int:
    probe = root
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free


def ensure_dir(p: Path) -> None:
    os.makedirs(long_path(p) if sys.platform == "win32" else p, exist_ok=True)
