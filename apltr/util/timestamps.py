"""
Capture-timestamp resolution.

Amazon's contentDate is UTC. iPhone EXIF dateTimeOriginal is LOCAL wall-clock with
no zone. Using UTC for the date folder puts anything shot after ~23:00 BST on the
wrong day, so dateTimeOriginal wins when present (Phase 0: 95.9% of stills).
"""
from __future__ import annotations
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .geo import timezone_at

# EXIF: "2026:11:27 19:14:10"  (also tolerates "2026-11-27T19:14:10")
_EXIF = re.compile(r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[T ](\d{2}):(\d{2}):(\d{2})")


def parse_exif_local(value: str | None) -> datetime | None:
    """Parse an EXIF datetime as naive local wall-clock. No zone conversion."""
    if not value:
        return None
    m = _EXIF.match(value.strip())
    if not m:
        return None
    try:
        return datetime(*(int(g) for g in m.groups()))  # type: ignore[arg-type]
    except ValueError:
        return None


def parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        s = value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def resolve_capture_local(
    date_time_original: str | None,
    date_time_digitized: str | None,
    content_date_utc: str | None,
    created_date_utc: str | None,
    tz_name: str = "Europe/London",
    location: str | None = None,
    media_kind: str = "photo",
    video_creation_date_utc: str | None = None,
) -> tuple[datetime, str]:
    """
    Return (naive local capture datetime, source tag).

    Source tag is one of: dateTimeOriginal | dateTimeDigitized | contentDate |
    createdDate(weak_date), with "+gps" appended when the UTC fallback was
    converted using a timezone derived from the file's GPS location rather than
    the configured default. The weak_date tag is surfaced in the manifest.

    NOTE on dateTimeOriginal: Amazon formats it like "2026-01-29T19:32:43.000Z",
    but that trailing Z is a LIE -- the value is local wall-clock at the capture
    location. Verified: a photo whose dateTimeOriginal read 19:32:43Z had a UTC
    contentDate of 02:32:43 the following day, 7 hours apart, GPS in Utah. So the
    zone suffix is ignored deliberately; treating it as UTC would misfile.

    !! contentDate MEANS DIFFERENT THINGS FOR PHOTOS AND VIDEOS !!
    Verified 2026-12-05 on real data:
      * photo nodes -- contentDate is genuine UTC (490/507 equal the UTC filename;
        the Utah HEIC's contentDate sat exactly 7h from its local dateTimeOriginal).
      * video nodes -- contentDate is LOCAL wall-clock, and video.creationDate is
        the UTC one. Proof: for four clips shot in Riga (UTC+3 in May) and London
        (UTC+1 in May), contentDate - creationDate was +3h and +1h respectively,
        matching the local offset exactly.
    Converting a video's contentDate as if it were UTC shifts it by a full offset
    and can move it to the wrong day. So videos take contentDate as-is.
    """
    for value, tag in ((date_time_original, "dateTimeOriginal"),
                       (date_time_digitized, "dateTimeDigitized")):
        if (dt := parse_exif_local(value)) is not None:
            return dt, tag

    if media_kind == "video":
        # contentDate is already local for videos; do NOT convert it.
        if (dt := parse_utc(content_date_utc)) is not None:
            return dt.replace(tzinfo=None), "contentDate(video-local)"
        # Only the true-UTC creationDate is left, so a zone is needed after all.
        if (dt := parse_utc(video_creation_date_utc)) is not None:
            zone = timezone_at(location)
            tz_v = ZoneInfo(zone) if zone else ZoneInfo(tz_name)
            return (dt.astimezone(tz_v).replace(tzinfo=None),
                    "video.creationDate" + ("+gps" if zone else ""))

    # Fallback: only a UTC instant is known, so the zone has to come from
    # somewhere. GPS beats a configured guess.
    gps_zone = timezone_at(location)
    suffix = ""
    if gps_zone:
        tz_name, suffix = gps_zone, "+gps"

    try:
        tz = ZoneInfo(tz_name)
    except Exception as exc:               # Windows has no system tz database
        raise RuntimeError(
            f"timezone {tz_name!r} unavailable ({exc}). Install the tzdata package: "
            "pip install tzdata"
        ) from exc
    for value, tag in ((content_date_utc, "contentDate"),
                       (created_date_utc, "createdDate(weak_date)")):
        if (dt := parse_utc(value)) is not None:
            return dt.astimezone(tz).replace(tzinfo=None), tag + suffix

    raise ValueError("no usable timestamp on node")
