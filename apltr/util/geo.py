"""
GPS location -> IANA timezone, for resolving the correct local capture day.

Needed only on the fallback path. A still's EXIF `dateTimeOriginal` is already
local wall-clock, so no lookup is required for it. But standalone VIDEOS carry no
dateTimeOriginal at all, so their day has to come from Amazon's UTC `contentDate`
-- and assuming a fixed home timezone puts a clip shot abroad on the wrong day.

Verified 2026-12-05: location "+40.306222-111.736625" -> America/Denver (UTC-7);
converting contentDate 2026-01-30T02:32:43Z gives 2026-01-29 19:32:43, matching
the sibling still's dateTimeOriginal to the second.
"""
from __future__ import annotations
import re

# ISO 6709: "+51.368217-0.861344" or with altitude "+51.3683-0.8613+95.5423"
_ISO6709 = re.compile(
    r"^\s*([+-]\d{1,3}(?:\.\d+)?)([+-]\d{1,3}(?:\.\d+)?)(?:[+-]\d+(?:\.\d+)?)?/?\s*$"
)

_tf = None
_tf_tried = False


def parse_location(value: str | None) -> tuple[float, float] | None:
    """Parse Amazon's ISO 6709 location string into (lat, lon)."""
    if not value:
        return None
    m = _ISO6709.match(value)
    if not m:
        return None
    try:
        lat, lon = float(m.group(1)), float(m.group(2))
    except ValueError:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    if lat == 0.0 and lon == 0.0:          # null island: a missing fix, not a place
        return None
    return lat, lon


def _finder():
    """Lazy, because TimezoneFinder loads a sizeable polygon dataset."""
    global _tf, _tf_tried
    if not _tf_tried:
        _tf_tried = True
        try:
            from timezonefinder import TimezoneFinder
            _tf = TimezoneFinder()
        except Exception:
            _tf = None                     # degrade gracefully; caller uses default
    return _tf


def timezone_at(value: str | None) -> str | None:
    """IANA zone name for an Amazon location string, or None."""
    coords = parse_location(value)
    if coords is None:
        return None
    tf = _finder()
    if tf is None:
        return None
    try:
        return tf.timezone_at(lat=coords[0], lng=coords[1])
    except Exception:
        return None
