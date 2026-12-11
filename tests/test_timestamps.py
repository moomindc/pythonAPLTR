from datetime import datetime

import pytest

from apltr.util.timestamps import parse_exif_local, resolve_capture_local


def test_exif_colon_format():
    assert parse_exif_local("2026:11:28 19:14:10") == datetime(2026, 11, 28, 19, 14, 10)


def test_exif_iso_format_also_tolerated():
    assert parse_exif_local("2026-11-28T19:14:10") == datetime(2026, 11, 28, 19, 14, 10)


def test_exif_garbage_is_none():
    for bad in (None, "", "not a date", "0000:00:00 00:00:00"):
        assert parse_exif_local(bad) is None


def test_exif_original_wins_and_is_not_zone_converted():
    dt, src = resolve_capture_local("2026:11:28 23:30:00", None,
                                    "2026-11-28T23:30:00.000Z", None)
    assert (dt, src) == (datetime(2026, 11, 28, 23, 30), "dateTimeOriginal")


def test_utc_fallback_converts_to_local():
    """A BST photo at 23:30 local is 22:30 UTC: it must land on the 28th, not the 29th."""
    dt, src = resolve_capture_local(None, None, "2026-06-28T22:30:00.000Z", None)
    assert dt == datetime(2026, 6, 28, 23, 30)      # BST = UTC+1
    assert src == "contentDate"


def test_winter_utc_offset_is_zero():
    dt, _ = resolve_capture_local(None, None, "2026-11-28T22:30:00.000Z", None)
    assert dt == datetime(2026, 11, 28, 22, 30)     # GMT in November


def test_digitized_is_second_choice():
    _, src = resolve_capture_local(None, "2026:11:28 19:14:10", None, None)
    assert src == "dateTimeDigitized"


def test_created_date_is_flagged_weak():
    _, src = resolve_capture_local(None, None, None, "2026-11-28T19:14:10.000Z")
    assert src == "createdDate(weak_date)"


def test_no_timestamp_at_all_raises():
    with pytest.raises(ValueError):
        resolve_capture_local(None, None, None, None)
