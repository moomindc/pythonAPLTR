"""
Filter-DSL builder. Amazon allows at most 8 filter parameters per request.

The live app sends only `type:(PHOTOS OR VIDEOS)`; we add status and kind
deliberately so trashed and pending nodes are never downloaded.
"""
from __future__ import annotations
from datetime import date, datetime, timedelta, timezone

MAX_FILTERS = 8


def _z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def media_types(photos: bool, videos: bool) -> str:
    kinds = (["PHOTOS"] if photos else []) + (["VIDEOS"] if videos else [])
    if not kinds:
        raise ValueError("at least one of photos/videos must be enabled")
    return "type:(" + " OR ".join(kinds) + ")"


PAD_DAYS = 1


def utc_bounds(start: date, end_exclusive: date,
               pad_days: int = PAD_DAYS) -> tuple[str, str]:
    """The exact [lo, hi] strings date_range() sends, for reconciling afterwards."""
    lo = datetime.combine(start - timedelta(days=pad_days), datetime.min.time(),
                          tzinfo=timezone.utc)
    hi = datetime.combine(end_exclusive + timedelta(days=pad_days),
                          datetime.min.time(), tzinfo=timezone.utc)
    return _z(lo), _z(hi)


def date_range(start: date, end_exclusive: date, pad_days: int = PAD_DAYS) -> str:
    """
    UTC range on `contentDate`.

    VERIFIED 2026-12-05: on /drive/v1/search the field is `contentDate`.
    `contentProperties.contentDate` returns HTTP 500 there (it is the /nodes
    spelling). `kind` and `contentProperties.*` are rejected by /search entirely.

    Padded by a day each side on purpose: contentDate is UTC but we file by LOCAL
    capture time, so a photo taken at 23:30 local can sit in the adjacent UTC day.
    The exact local-date filter is applied client-side after resolution.

    WHY ONE DAY IS ENOUGH: UTC offsets span -12h..+14h, so a local capture day
    always lies within one day of its UTC day. Measured 2026-12-11 over the 11,096
    cached nodes: every capture_local is within 14h of its contentDate. The
    scanner still counts any node beyond the pad (ScanStats.drifted) as a canary.
    """
    lo, hi = utc_bounds(start, end_exclusive, pad_days)
    return f"contentDate:[{lo} TO {hi}]"


def build(photos: bool = True, videos: bool = True,
          start: date | None = None, end_exclusive: date | None = None,
          available_only: bool = True) -> str:
    """Filters for /drive/v1/search. `kind` is NOT valid here -- see date_range()."""
    parts = [media_types(photos, videos)]
    if available_only:
        parts.append("status:(AVAILABLE)")
    if start and end_exclusive:
        parts.append(date_range(start, end_exclusive))
    if len(parts) > MAX_FILTERS:
        raise ValueError(f"{len(parts)} filters exceeds Amazon's limit of {MAX_FILTERS}")
    return " AND ".join(parts)
