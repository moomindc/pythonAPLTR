"""
Read the capturing device's model out of a QuickTime / MP4 file. READ-ONLY.

Why this exists (PRD open question 9, SPEC N-2, Phase 0 F-12): Amazon's API has no
make/model for video nodes, so standalone clips used to land in _Unsorted. The
files themselves DO record it -- an iPhone writes

    moov/meta/keys  "com.apple.quicktime.model"  ->  moov/meta/ilst  "iPhone 15 Pro"

which is the same string EXIF carries on that phone's stills, so a clip files into
the same model folder as its photos. Android writes "com.android.model" the same
way; older QuickTime writers use the classic user-data atom moov/udta/(c)mod.

Only box headers and the `moov` box are read: a multi-GB `mdat` is seeked over,
never loaded. Any parse problem returns None (the clip then stays in _Unsorted
with reason video_no_model) -- this never raises into a download.
"""
from __future__ import annotations
import struct
from pathlib import Path
from typing import BinaryIO, Iterator

# Keys in preference order. Make is not used for filing (stills file by model only).
MODEL_KEYS = ("com.apple.quicktime.model", "com.android.model")
UDTA_MODEL = b"\xa9mod"
MAX_MOOV = 256 << 20          # a moov this large is not a phone clip; give up
_CONTAINERS = {b"moov", b"udta", b"meta", b"trak", b"mdia", b"minf"}


def _boxes(buf: bytes, start: int = 0, end: int | None = None) -> Iterator[tuple[bytes, int, int]]:
    """Yield (type, payload_start, payload_end) for boxes in buf[start:end]."""
    end = len(buf) if end is None else end
    i = start
    while i + 8 <= end:
        size, kind = struct.unpack_from(">I4s", buf, i)
        hdr = 8
        if size == 1:
            if i + 16 > end:
                return
            size = struct.unpack_from(">Q", buf, i + 8)[0]
            hdr = 16
        elif size == 0:
            size = end - i
        if size < hdr or i + size > end:
            return
        yield kind, i + hdr, i + size
        i += size


def _read_moov(fh: BinaryIO) -> bytes | None:
    """Find the top-level moov box by seeking over the others."""
    fh.seek(0, 2)
    file_end = fh.tell()
    pos = 0
    while pos + 8 <= file_end:
        fh.seek(pos)
        head = fh.read(16)
        if len(head) < 8:
            return None
        size, kind = struct.unpack_from(">I4s", head)
        hdr = 8
        if size == 1:
            if len(head) < 16:
                return None
            size, hdr = struct.unpack_from(">Q", head, 8)[0], 16
        elif size == 0:
            size = file_end - pos
        if size < hdr:
            return None
        if kind == b"moov":
            if size > MAX_MOOV:
                return None
            fh.seek(pos + hdr)
            return fh.read(size - hdr)
        pos += size
    return None


def _meta_children_start(buf: bytes, a: int, b: int) -> int:
    """
    QuickTime `meta` boxes hold children directly; ISO `meta` boxes start with a
    4-byte version/flags. Tell them apart by whether a plausible box header follows.
    """
    if a + 8 <= b:
        size, kind = struct.unpack_from(">I4s", buf, a)
        if 8 <= size <= b - a and kind.isalpha():
            return a
    return a + 4


def _mdta_values(buf: bytes, a: int, b: int) -> dict[str, str]:
    """Decode a meta box's keys + ilst into {key name: UTF-8 string value}."""
    start = _meta_children_start(buf, a, b)
    keys: list[str] = []
    ilst: tuple[int, int] | None = None
    for kind, ka, kb in _boxes(buf, start, b):
        if kind == b"keys" and kb - ka >= 8:
            count = struct.unpack_from(">I", buf, ka + 4)[0]
            j = ka + 8
            for _ in range(count):
                if j + 8 > kb:
                    break
                ksize = struct.unpack_from(">I", buf, j)[0]
                if ksize < 8 or j + ksize > kb:
                    break
                keys.append(buf[j + 8:j + ksize].decode("utf-8", "replace"))
                j += ksize
        elif kind == b"ilst":
            ilst = (ka, kb)
    out: dict[str, str] = {}
    if not ilst:
        return out
    for kind, ia, ib in _boxes(buf, *ilst):
        idx = struct.unpack(">I", kind)[0]          # 1-based index into keys
        if not 1 <= idx <= len(keys):
            continue
        for dkind, da, db in _boxes(buf, ia, ib):
            if dkind == b"data" and db - da >= 8:
                dtype = struct.unpack_from(">I", buf, da)[0] & 0xFFFFFF
                if dtype == 1:                       # UTF-8 text
                    out[keys[idx - 1]] = buf[da + 8:db].decode("utf-8", "replace")
    return out


def _udta_model(buf: bytes, a: int, b: int) -> str | None:
    """Classic QuickTime user data: (c)mod -> [len:2][lang:2][text]."""
    for kind, ua, ub in _boxes(buf, a, b):
        if kind == UDTA_MODEL and ub - ua >= 4:
            n = struct.unpack_from(">H", buf, ua)[0]
            return buf[ua + 4:ua + 4 + n].decode("utf-8", "replace")
    return None


def video_model(path: Path) -> str | None:
    """The device model recorded inside a video file, trimmed, or None."""
    try:
        with open(path, "rb") as fh:
            moov = _read_moov(fh)
        if moov is None:
            return None
        found: dict[str, str] = {}
        udta: str | None = None
        for kind, a, b in _boxes(moov):
            if kind == b"meta":
                found.update(_mdta_values(moov, a, b))
            elif kind == b"udta":
                udta = udta or _udta_model(moov, a, b)
                for k2, a2, b2 in _boxes(moov, a, b):
                    if k2 == b"meta":
                        found.update(_mdta_values(moov, a2, b2))
        for key in MODEL_KEYS:
            if (v := found.get(key, "").strip().strip("\x00").strip()):
                return v
        if udta and (v := udta.strip().strip("\x00").strip()):
            return v
    except Exception:
        return None
    return None
