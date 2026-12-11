"""
"Never miss a photo" -- the guarantees behind it, asserted end to end.

1. An enumeration that comes back short, or shifts under us, is an ERROR, never a
   quietly smaller result (api.search + Amazon's `count`).
2. `sync` re-asks Amazon about the whole window every run, so a photo uploaded
   after an earlier scan of its day is still found (late uploads are common).
3. A repeat run transfers 0 bytes; an interrupted run resumes.
4. A file deleted from Amazon after it was cached is not downloaded from the
   stale cache, and reappears if it comes back.

No network: the Amazon client is replaced by an in-memory fake (or, for the
paging tests, the real client over an httpx.MockTransport).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from apltr import cli
from apltr.api.client import AmazonPhotos, ApiBreakage, trusted_url
from apltr.api.models import Node
from apltr.auth.session import SessionExpired
from apltr.index.store import Store


# ----------------------------------------------------------------- fixtures

def _photo(nid: str, day: str, body: bytes, model="iPhone 15 Pro", live: bytes | None = None):
    raw = {
        "id": nid, "name": f"{day}_12-00-00_{nid}.heic", "kind": "FILE",
        "status": "AVAILABLE", "ownerId": "OWNER", "createdDate": f"{day}T12:00:00.000Z",
        "contentProperties": {
            "contentType": "image/heic", "extension": "heic", "size": len(body),
            "md5": hashlib.md5(body).hexdigest(), "contentDate": f"{day}T12:00:00.000Z",
            "image": {"make": "Apple", "model": model,
                      "dateTimeOriginal": f"{day}T13:00:00.000Z"},
        },
    }
    if live is not None:
        raw["childAssetTypeInfo"] = [{"assetType": "LIVE_VIDEO"}]
        raw["assets"] = [{
            "id": nid + "-mov", "kind": "ASSET", "ownerId": "OWNER",
            "assetProperties": {"assetType": "LIVE_VIDEO"},
            "contentProperties": {"contentType": "video/quicktime", "extension": "qt",
                                  "size": len(live), "md5": hashlib.md5(live).hexdigest(),
                                  "contentDate": f"{day}T12:00:00.000Z"},
        }]
    return raw


class FakeAmazon:
    """Stands in for AmazonPhotos: a mutable library, and a download counter."""

    def __init__(self):
        self.library: dict[str, dict] = {}     # node id -> raw node
        self.blobs: dict[str, bytes] = {}      # node/asset id -> bytes
        self.downloads: list[str] = []
        self.expire_after: int | None = None

    def add(self, raw, body: bytes, live: bytes | None = None):
        self.library[raw["id"]] = raw
        self.blobs[raw["id"]] = body
        if live is not None:
            self.blobs[raw["id"] + "-mov"] = live

    def search(self, filters):
        # Date filtering is server-side in reality; returning everything is a
        # superset, which the client-side capture-date window then narrows.
        for raw in list(self.library.values()):
            yield Node.model_validate(raw)

    def content_stream_by_id(self, node_id, owner_id=None):
        if self.expire_after is not None and len(self.downloads) >= self.expire_after:
            raise SessionExpired("HTTP 401 (test)")
        self.downloads.append(node_id)
        body = self.blobs[node_id]

        class R:
            def iter_bytes(self, n):
                yield body

            def close(self):
                pass
        return R()


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "out"
    cfgfile = tmp_path / "apltr.yaml"
    cfgfile.write_text(f"destination:\n  root: {json.dumps(str(root))}\n"
                       "transfer:\n  requests_per_second: 0\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "STATE", tmp_path / ".apltr" / "state.db")
    fake = FakeAmazon()
    monkeypatch.setattr(cli, "_api", lambda cfg: fake)
    run = lambda *a: CliRunner().invoke(cli.app, list(a))   # noqa: E731
    return fake, root, run


def _files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*")
            if p.is_file() and "_apltr" not in p.parts}


# ----------------------------------------------------------------- sync, end to end

def test_sync_downloads_window_and_repeat_run_moves_zero_bytes(env):
    fake, root, run = env
    fake.add(_photo("a", "2026-03-14", b"A" * 10, live=b"M" * 7), b"A" * 10, b"M" * 7)
    fake.add(_photo("b", "2026-03-20", b"B" * 10, model="iPhone 14"), b"B" * 10)
    fake.add(_photo("x", "2026-04-02", b"X" * 10), b"X" * 10)       # outside window

    r = run("sync", "--from", "2026-03-01", "--to", "2026-03-31")
    assert r.exit_code == 0, r.output
    assert _files(root) == {
        "iPhone15Pro/2026/2026-03-14/2026-03-14_12-00-00_a.heic",
        "iPhone15Pro/2026/2026-03-14/2026-03-14_12-00-00_a.MOV",
        "iPhone14/2026/2026-03-20/2026-03-20_12-00-00_b.heic",
    }
    assert "Window complete" in r.output

    fake.downloads.clear()
    r = run("sync", "--from", "2026-03-01", "--to", "2026-03-31")
    assert r.exit_code == 0, r.output
    assert fake.downloads == []                       # idempotent: 0 bytes


def test_late_upload_into_an_already_synced_window_is_found(env):
    """The bug this guards: the window was 'scanned', so it was never asked again."""
    fake, root, run = env
    fake.add(_photo("a", "2026-03-14", b"A" * 10), b"A" * 10)
    assert run("sync", "--from", "2026-03-01", "--to", "2026-03-31").exit_code == 0

    # Dawn's phone uploads its backlog a week later -- a photo from 10 March.
    fake.add(_photo("late", "2026-03-10", b"L" * 10, model="iPhone 14"), b"L" * 10)
    r = run("sync", "--from", "2026-03-01", "--to", "2026-03-31")
    assert r.exit_code == 0, r.output
    assert "iPhone14/2026/2026-03-10/2026-03-10_12-00-00_late.heic" in _files(root)


def test_no_rescan_trusts_the_cache(env):
    fake, root, run = env
    fake.add(_photo("a", "2026-03-14", b"A" * 10), b"A" * 10)
    run("sync", "--from", "2026-03-01", "--to", "2026-03-31")
    fake.add(_photo("late", "2026-03-10", b"L" * 10), b"L" * 10)
    r = run("sync", "--from", "2026-03-01", "--to", "2026-03-31", "--no-rescan")
    assert "late" not in " ".join(_files(root))       # documented trade-off
    assert r.exit_code == 0


def test_interrupted_by_expired_session_exits_3_and_resumes(env):
    fake, root, run = env
    for i in range(5):
        fake.add(_photo(f"p{i}", "2026-03-14", bytes([65 + i]) * 10), bytes([65 + i]) * 10)
    fake.expire_after = 2
    r = run("sync", "--from", "2026-03-14", "--to", "2026-03-14", "--workers", "1")
    assert r.exit_code == 3, r.output
    assert "still not on disk" in r.output

    fake.expire_after = None
    r = run("sync", "--from", "2026-03-14", "--to", "2026-03-14")
    assert r.exit_code == 0, r.output
    assert len(_files(root)) == 5
    assert "Window complete" in r.output


def test_deleted_in_amazon_is_not_downloaded_from_stale_cache(env):
    fake, root, run = env
    fake.add(_photo("keep", "2026-03-14", b"K" * 10), b"K" * 10)
    fake.add(_photo("junk", "2026-03-14", b"J" * 10), b"J" * 10)
    assert run("scan", "--from", "2026-03-14", "--to", "2026-03-14").exit_code == 0

    del fake.library["junk"]                           # receipt screenshot deleted
    r = run("sync", "--from", "2026-03-14", "--to", "2026-03-14")
    assert r.exit_code == 0, r.output
    assert fake.downloads == ["keep"]

    fake.add(_photo("junk", "2026-03-14", b"J" * 10), b"J" * 10)   # restored from trash
    r = run("sync", "--from", "2026-03-14", "--to", "2026-03-14")
    assert "junk" in fake.downloads


def test_verify_reports_files_never_downloaded(env):
    fake, root, run = env
    for i in range(3):
        fake.add(_photo(f"p{i}", "2026-03-14", bytes([65 + i]) * 10), bytes([65 + i]) * 10)
    run("sync", "--from", "2026-03-14", "--to", "2026-03-14", "--limit", "1")
    r = run("verify", "--from", "2026-03-14", "--to", "2026-03-14")
    assert r.exit_code == 1
    assert "2 file(s) in this window were never downloaded" in r.output


def test_live_photo_motion_advertised_but_absent_is_reported(env):
    fake, root, run = env
    raw = _photo("a", "2026-03-14", b"A" * 10)
    raw["childAssetTypeInfo"] = [{"assetType": "LIVE_VIDEO"}]       # but no assets
    fake.add(raw, b"A" * 10)
    r = run("scan", "--from", "2026-03-14", "--to", "2026-03-14")
    assert "advertise a motion file that Amazon did not list" in r.output


# ----------------------------------------------------------------- paging guards

def _client(pages, counts):
    calls = {"n": 0}

    def handler(request):
        i = calls["n"]
        calls["n"] += 1
        body = {"data": pages[i] if i < len(pages) else []}
        if counts[min(i, len(counts) - 1)] is not None:
            body["count"] = counts[min(i, len(counts) - 1)]
        return httpx.Response(200, json=body)
    return AmazonPhotos(httpx.Client(base_url="https://www.amazon.co.uk",
                                     transport=httpx.MockTransport(handler)))


def _n(i):
    return {"id": f"n{i}", "name": f"{i}.jpg"}


def test_search_accepts_a_complete_enumeration():
    api = _client([[_n(0), _n(1)], [_n(2)]], [3])
    assert [n.id for n in api.search("f", limit=2)] == ["n0", "n1", "n2"]


def test_search_refuses_a_short_enumeration():
    api = _client([[_n(0), _n(1)], [_n(2)]], [5])
    with pytest.raises(ApiBreakage, match="incomplete enumeration"):
        list(api.search("f", limit=2))


def test_search_refuses_a_library_that_changed_mid_scan():
    api = _client([[_n(0), _n(1)], [_n(2)]], [3, 4])
    with pytest.raises(ApiBreakage, match="changed during the scan"):
        list(api.search("f", limit=2))


def test_search_drops_page_overlap_duplicates():
    api = _client([[_n(0), _n(1)], [_n(1)]], [2])
    assert [n.id for n in api.search("f", limit=2)] == ["n0", "n1"]


def test_search_without_count_still_works():
    api = _client([[_n(0)]], [None])
    assert [n.id for n in api.search("f", limit=2)] == ["n0"]


# ----------------------------------------------------------------- cookie safety

@pytest.mark.parametrize("url,ok", [
    ("https://content-eu.drive.amazonaws.com/cdproxy", True),
    ("https://www.amazon.co.uk/drive/v1", True),
    ("https://content-na.drive.amazonaws.com", True),
    ("http://content-eu.drive.amazonaws.com", False),        # not TLS
    ("https://evil.example/amazonaws.com", False),
    ("https://amazonaws.com.evil.example", False),
    ("https://notamazon.co.uk", False),
])
def test_cookies_only_go_to_amazon_over_https(url, ok):
    assert trusted_url(url) is ok


def test_store_gone_flag_is_cleared_when_seen_again(tmp_path):
    s = Store(tmp_path / "s.db")
    rec = {"node_id": "A", "name": "a", "size": 1, "md5": "m",
           "content_date_utc": "2026-03-14T12:00:00Z", "capture_local": "2026-03-14T13:00:00",
           "media_kind": "photo", "filing_reason": "model_match", "raw_json": "{}"}
    s.upsert_node(rec, seen_utc="2026-01-01T00:00:00+00:00")
    assert s.mark_unseen_gone("2026-03-13T00:00:00.000Z", "2026-03-16T00:00:00.000Z",
                              "2026-02-01T00:00:00+00:00") == 1
    assert s.nodes_between("2026-03-14", "2026-03-14") == []
    assert len(s.nodes_between("2026-03-14", "2026-03-14", include_gone=True)) == 1
    s.upsert_node(rec)
    assert len(s.nodes_between("2026-03-14", "2026-03-14")) == 1
    s.close()
