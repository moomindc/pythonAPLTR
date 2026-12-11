from datetime import date

import pytest

from apltr.api import filters as F


def test_search_uses_contentDate_not_the_nodes_spelling():
    """contentProperties.contentDate returns HTTP 500 on /search. Verified 2026-12-05."""
    f = F.build(start=date(2026, 11, 26), end_exclusive=date(2026, 11, 29))
    assert "contentDate:[" in f
    assert "contentProperties.contentDate" not in f


def test_no_kind_filter_on_search():
    """`kind` is rejected by /search with 'Invalid fieldName'."""
    assert "kind:" not in F.build(start=date(2026, 1, 1), end_exclusive=date(2026, 1, 2))


def test_date_range_is_padded_for_local_time_resolution():
    """Padding lets a 23:30-local photo in an adjacent UTC day still be found."""
    f = F.date_range(date(2026, 11, 26), date(2026, 11, 29), pad_days=1)
    assert "2026-11-25T00:00:00.000Z" in f
    assert "2026-11-30T00:00:00.000Z" in f


def test_media_type_selection():
    assert F.media_types(True, True) == "type:(PHOTOS OR VIDEOS)"
    assert F.media_types(True, False) == "type:(PHOTOS)"
    assert F.media_types(False, True) == "type:(VIDEOS)"
    with pytest.raises(ValueError):
        F.media_types(False, False)


def test_status_available_always_present():
    assert "status:(AVAILABLE)" in F.build()


def test_filter_count_within_amazon_limit():
    f = F.build(start=date(2026, 1, 1), end_exclusive=date(2026, 2, 1))
    assert len(f.split(" AND ")) <= F.MAX_FILTERS
