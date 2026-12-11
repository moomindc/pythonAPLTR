from datetime import datetime

from apltr.util.geo import parse_location, timezone_at
from apltr.util.timestamps import resolve_capture_local

UTAH = "+40.306222-111.736625"        # America/Denver, UTC-7 in January
UK = "+51.368217-0.861344"            # Europe/London
UK_WITH_ALT = "+51.368303-0.861314+95.542280"


def test_parses_iso6709():
    assert parse_location(UTAH) == (40.306222, -111.736625)
    assert parse_location(UK) == (51.368217, -0.861344)


def test_parses_with_altitude_component():
    assert parse_location(UK_WITH_ALT) == (51.368303, -0.861314)


def test_rejects_junk_and_null_island():
    for bad in (None, "", "nonsense", "51.368,-0.861", "+0+0", "+95.0-0.5"):
        assert parse_location(bad) is None


def test_timezone_lookup():
    assert timezone_at(UTAH) == "America/Denver"
    assert timezone_at(UK) == "Europe/London"
    assert timezone_at("garbage") is None


def test_gps_fixes_the_day_for_a_video_shot_abroad():
    """
    The real IMG_0736 case. Amazon's UTC contentDate is 30 Jan 02:32, but the clip
    was shot at 19:32 on the 29th in Utah. Without GPS we would file it on the 30th.
    """
    dt, src = resolve_capture_local(None, None, "2026-01-30T02:32:43.577Z", None,
                                    "Europe/London", location=UTAH)
    assert dt.replace(microsecond=0) == datetime(2026, 1, 29, 19, 32, 43)
    assert src == "contentDate+gps"


def test_without_gps_the_same_file_lands_on_the_wrong_day():
    """Documents precisely what the GPS lookup prevents."""
    dt, src = resolve_capture_local(None, None, "2026-01-30T02:32:43.577Z", None,
                                    "Europe/London")
    assert dt.date() == datetime(2026, 1, 30).date()      # wrong day
    assert src == "contentDate"


def test_exif_original_still_wins_over_gps():
    """GPS is only for the fallback; dateTimeOriginal is already local."""
    dt, src = resolve_capture_local("2026:01:29 19:32:43", None,
                                    "2026-01-30T02:32:43Z", None,
                                    "Europe/London", location=UTAH)
    assert (dt, src) == (datetime(2026, 1, 29, 19, 32, 43), "dateTimeOriginal")


def test_gps_respects_dst():
    summer, _ = resolve_capture_local(None, None, "2026-06-15T12:00:00Z", None,
                                      "UTC", location=UK)
    winter, _ = resolve_capture_local(None, None, "2026-11-15T12:00:00Z", None,
                                      "UTC", location=UK)
    assert summer.hour == 13      # BST
    assert winter.hour == 12      # GMT


def test_weak_date_tag_keeps_its_marker_with_gps():
    _, src = resolve_capture_local(None, None, None, "2026-01-30T02:32:43Z",
                                   "Europe/London", location=UTAH)
    assert src == "createdDate(weak_date)+gps"


# ---------------------------------------------------------------------------
# contentDate means different things for photos and videos. Verified on real
# data 2026-12-05: for four clips, contentDate - video.creationDate equalled the
# local UTC offset exactly (+3h Riga in May, +1h London in May), proving
# contentDate is the LOCAL value on video nodes and creationDate the UTC one.
# ---------------------------------------------------------------------------
RIGA = "+56.9496+024.1052"


def test_video_contentDate_is_local_and_not_converted():
    """A Riga clip at 21:46 local must stay 21:46, not become 00:46 the next day."""
    dt, src = resolve_capture_local(None, None, "2026-05-01T21:46:15.000Z", None,
                                    "Europe/London", location=RIGA,
                                    media_kind="video",
                                    video_creation_date_utc="2026-05-01T18:46:15.000Z")
    assert dt == datetime(2026, 5, 1, 21, 46, 15)
    assert src == "contentDate(video-local)"


def test_video_utah_clip_keeps_its_evening():
    """The real IMG_0736-era clip: 20:12 local on the 29th, not 13:12."""
    dt, src = resolve_capture_local(None, None, "2026-01-29T20:12:28.000Z", None,
                                    "Europe/London", location=UTAH,
                                    media_kind="video",
                                    video_creation_date_utc="2026-01-29T20:12:28.070Z")
    assert dt.replace(microsecond=0) == datetime(2026, 1, 29, 20, 12, 28)
    assert src == "contentDate(video-local)"


def test_video_falls_back_to_creationDate_with_gps():
    dt, src = resolve_capture_local(None, None, None, None, "Europe/London",
                                    location=RIGA, media_kind="video",
                                    video_creation_date_utc="2026-05-01T18:46:15.000Z")
    assert dt == datetime(2026, 5, 1, 21, 46, 15)      # UTC+3 in May
    assert src == "video.creationDate+gps"


def test_photo_contentDate_is_still_treated_as_utc():
    """Photos keep the old behaviour: contentDate genuinely is UTC there."""
    dt, src = resolve_capture_local(None, None, "2026-01-30T02:32:43.577Z", None,
                                    "Europe/London", location=UTAH,
                                    media_kind="photo")
    assert dt.replace(microsecond=0) == datetime(2026, 1, 29, 19, 32, 43)
    assert src == "contentDate+gps"
