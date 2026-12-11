"""
Ledger invariants around twin node ids.

Amazon can expose one set of bytes under two node ids (a Live Photo motion asset
listed twice). Both file to one destination path, so the ledger has to be able to
record the second one instead of aborting the run -- see `prune_duplicate_assets`
and the partial unique index on download(local_path).
"""
import sqlite3

import pytest

from apltr.index.store import SCHEMA_VERSION, Store

LEGACY = """
CREATE TABLE node (
  node_id TEXT PRIMARY KEY, name TEXT NOT NULL, content_type TEXT, extension TEXT,
  size INTEGER NOT NULL, md5 TEXT NOT NULL, content_date_utc TEXT NOT NULL,
  capture_local TEXT, capture_source TEXT, camera_make TEXT, camera_model TEXT,
  media_kind TEXT NOT NULL, video_duration REAL, model_folder TEXT, owner TEXT,
  filing_reason TEXT NOT NULL, parent_node_id TEXT, asset_type TEXT,
  content_identifier TEXT, owner_id TEXT, raw_json TEXT NOT NULL,
  first_seen_utc TEXT NOT NULL, last_seen_utc TEXT NOT NULL
);
CREATE TABLE download (
  node_id TEXT PRIMARY KEY, local_path TEXT NOT NULL, status TEXT NOT NULL,
  bytes INTEGER, md5_actual TEXT, attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT, completed_utc TEXT
);
CREATE UNIQUE INDEX idx_download_path ON download(local_path);
CREATE TABLE run (
  run_id TEXT PRIMARY KEY, command TEXT NOT NULL, date_from TEXT, date_to TEXT,
  started_utc TEXT NOT NULL, finished_utc TEXT, outcome TEXT,
  files_ok INTEGER DEFAULT 0, files_failed INTEGER DEFAULT 0,
  files_skipped INTEGER DEFAULT 0, bytes_total INTEGER DEFAULT 0
);
"""


def _node(store, node_id, **over):
    rec = {"node_id": node_id, "name": "2026-03-07_09-58-24_402.MOV",
           "size": 4892024, "md5": "d094", "content_date_utc": "2026-03-07T09:58:24Z",
           "capture_local": "2026-03-07T09:58:24", "capture_source": "exif",
           "media_kind": "video", "model_folder": "iPhone14", "owner": "dan",
           "filing_reason": "parent", "parent_node_id": "PARENT",
           "asset_type": "LIVE_VIDEO", "raw_json": "{}"}
    rec.update(over)
    store.upsert_node(rec)


def test_duplicate_rows_may_share_a_path(tmp_path):
    s = Store(tmp_path / "state.db")
    s.mark("A", r"D:\P\a.MOV", "complete", nbytes=5, md5_actual="d094")
    s.mark("B", r"D:\P\a.MOV", "duplicate", md5_actual="d094", error="twin of A")
    assert s.download_row("B")["status"] == "duplicate"
    s.close()


def test_two_owners_of_one_path_are_still_refused(tmp_path):
    s = Store(tmp_path / "state.db")
    s.mark("A", r"D:\P\a.MOV", "complete", nbytes=5)
    with pytest.raises(sqlite3.IntegrityError):
        s.mark("B", r"D:\P\a.MOV", "complete", nbytes=5)
    s.close()


def test_settled_ids_covers_everything_with_bytes_on_disk(tmp_path):
    s = Store(tmp_path / "state.db")
    s.mark("A", r"D:\P\a.MOV", "complete")
    s.mark("B", r"D:\P\b.MOV", "skipped")
    s.mark("C", r"D:\P\a.MOV", "duplicate")
    s.mark("D", r"D:\P\d.MOV", "failed", error="boom")
    assert s.settled_ids() == {"A", "B", "C"}
    s.close()


def test_path_owner_names_the_other_node_only(tmp_path):
    s = Store(tmp_path / "state.db")
    s.mark("A", r"D:\P\a.MOV", "skipped")
    s.mark("C", r"D:\P\c.MOV", "duplicate")
    assert s.path_owner(r"D:\P\a.MOV", "B") == "A"
    assert s.path_owner(r"D:\P\a.MOV", "A") is None
    assert s.path_owner(r"D:\P\c.MOV", "B") is None      # duplicates own nothing
    assert s.path_owner(r"D:\P\nope.MOV", "B") is None
    s.close()


def test_migration_prunes_the_twin_that_never_downloaded(tmp_path):
    db = tmp_path / "state.db"
    con = sqlite3.connect(db)
    con.executescript(LEGACY)
    con.close()
    s = Store(db)
    _node(s, "ChG")                      # twin with no download row
    _node(s, "zKcd")
    s.mark("zKcd", r"D:\P\a.MOV", "skipped", md5_actual="d094")
    s.con.execute("PRAGMA user_version=0")       # pretend we are back on v1
    s.close()

    s = Store(db)
    kept = {r["node_id"] for r in s.con.execute("SELECT node_id FROM node")}
    assert kept == {"zKcd"}
    assert s.notes and "duplicate child-asset" in s.notes[0]
    s.close()


def test_migration_rebuilds_the_index_as_partial(tmp_path):
    db = tmp_path / "state.db"
    con = sqlite3.connect(db)
    con.executescript(LEGACY)
    con.close()
    s = Store(db)
    sql = s.con.execute("SELECT sql FROM sqlite_master WHERE name='idx_download_path'"
                        ).fetchone()["sql"]
    assert "WHERE status <> 'duplicate'" in sql
    s.mark("A", r"D:\P\a.MOV", "complete")
    s.mark("B", r"D:\P\a.MOV", "duplicate")       # would have failed on v1
    s.close()


def test_migration_runs_once(tmp_path):
    db = tmp_path / "state.db"
    s = Store(db)
    assert s.notes == []
    v = s.con.execute("PRAGMA user_version").fetchone()[0]
    s.close()
    assert v == SCHEMA_VERSION


def test_unrelated_siblings_are_not_pruned(tmp_path):
    db = tmp_path / "state.db"
    s = Store(db)
    _node(s, "A", md5="one")
    _node(s, "B", md5="two")                      # same parent, different bytes
    _node(s, "C", parent_node_id="OTHER")
    s.con.execute("PRAGMA user_version=0")
    s.close()
    s = Store(db)
    assert len({r["node_id"] for r in s.con.execute("SELECT node_id FROM node")}) == 3
    s.close()


# ---- scan coverage: cached nodes are not evidence that a range was scanned ----

def test_scan_gaps_credits_only_clean_scans(tmp_path):
    s = Store(tmp_path / "state.db")
    for frm, to, outcome in [("2026-01-28", "2026-01-30", "ok"),
                             ("2026-02-01", "2026-02-03", "auth")]:
        rid = s.start_run("scan", frm, to)
        s.finish_run(rid, outcome, 0, 0, 0, 0)
    assert s.scan_gaps("2026-01-28", "2026-01-30") == []
    assert s.scan_gaps("2026-02-01", "2026-02-03") == [("2026-02-01", "2026-02-03")]
    s.close()


def test_scan_gaps_merges_and_splits_ranges(tmp_path):
    s = Store(tmp_path / "state.db")
    rid = s.start_run("scan", "2026-01-05", "2026-01-06")
    s.finish_run(rid, "ok", 0, 0, 0, 0)
    assert s.scan_gaps("2026-01-01", "2026-01-09") == [
        ("2026-01-01", "2026-01-04"), ("2026-01-07", "2026-01-09")]
    s.close()


def test_cached_nodes_do_not_imply_coverage(tmp_path):
    """The January trap: strays filed by EXIF date inside an unscanned range."""
    s = Store(tmp_path / "state.db")
    _node(s, "stray", capture_local="2026-01-15T10:00:00")
    rid = s.start_run("scan", "2026-03-01", "2026-03-02")
    s.finish_run(rid, "ok", 0, 0, 0, 0)
    assert len(s.nodes_between("2026-01-01", "2026-01-27")) == 1
    assert s.scan_gaps("2026-01-01", "2026-01-27") == [("2026-01-01", "2026-01-27")]
    s.close()


def test_sync_runs_do_not_count_as_scans(tmp_path):
    s = Store(tmp_path / "state.db")
    rid = s.start_run("sync", "2026-01-01", "2026-01-02")
    s.finish_run(rid, "ok", 5, 0, 0, 0)
    assert s.scan_gaps("2026-01-01", "2026-01-02") == [("2026-01-01", "2026-01-02")]
    s.close()


def test_earliest_cached_day(tmp_path):
    s = Store(tmp_path / "state.db")
    assert s.earliest_cached_day() is None
    _node(s, "a", capture_local="2026-05-02T08:00:00")
    _node(s, "b", capture_local="2026-01-09T08:00:00")
    assert s.earliest_cached_day() == "2026-01-09"
    s.close()
