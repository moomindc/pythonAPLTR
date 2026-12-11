"""SQLite state: node cache, download ledger, runs. WAL, single file."""
from __future__ import annotations
import sqlite3
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS node (
  node_id TEXT PRIMARY KEY, name TEXT NOT NULL, content_type TEXT, extension TEXT,
  size INTEGER NOT NULL, md5 TEXT NOT NULL, content_date_utc TEXT NOT NULL,
  capture_local TEXT, capture_source TEXT, camera_make TEXT, camera_model TEXT,
  media_kind TEXT NOT NULL, video_duration REAL, model_folder TEXT, owner TEXT,
  filing_reason TEXT NOT NULL, parent_node_id TEXT, asset_type TEXT,
  content_identifier TEXT, owner_id TEXT, raw_json TEXT NOT NULL,
  first_seen_utc TEXT NOT NULL, last_seen_utc TEXT NOT NULL,
  gone_utc TEXT,  -- set when a complete scan of its window no longer returns it
  file_model TEXT -- device model read from the downloaded file itself (videos);
                  -- never written by a scan, so it survives every re-scan
);
CREATE INDEX IF NOT EXISTS idx_node_date  ON node(content_date_utc);
CREATE INDEX IF NOT EXISTS idx_node_md5   ON node(md5);
CREATE INDEX IF NOT EXISTS idx_node_model ON node(model_folder);
CREATE INDEX IF NOT EXISTS idx_node_cap   ON node(capture_local);

CREATE TABLE IF NOT EXISTS download (
  node_id TEXT PRIMARY KEY, local_path TEXT NOT NULL, status TEXT NOT NULL,
  bytes INTEGER, md5_actual TEXT, attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT, completed_utc TEXT
);
-- One file, one owning node -- except for status='duplicate' rows, which record
-- a second Amazon id for bytes already filed under the owner's path.
CREATE UNIQUE INDEX IF NOT EXISTS idx_download_path ON download(local_path)
  WHERE status <> 'duplicate';

CREATE TABLE IF NOT EXISTS run (
  run_id TEXT PRIMARY KEY, command TEXT NOT NULL, date_from TEXT, date_to TEXT,
  started_utc TEXT NOT NULL, finished_utc TEXT, outcome TEXT,
  files_ok INTEGER DEFAULT 0, files_failed INTEGER DEFAULT 0,
  files_skipped INTEGER DEFAULT 0, bytes_total INTEGER DEFAULT 0
);
"""


SCHEMA_VERSION = 4

# A node is "settled" when there is nothing left to download for it: the bytes are
# on disk, verified, whether this run wrote them (complete), found them already
# there (skipped), or found them filed under a twin node id (duplicate).
SETTLED = ("complete", "skipped", "duplicate")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")
        self.notes: list[str] = []
        self.con.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        v = self.con.execute("PRAGMA user_version").fetchone()[0]
        if v >= SCHEMA_VERSION:
            return
        if v < 2:
            # v1 made local_path unique over every row, so a second node id for the
            # same bytes could not be recorded at all -- it aborted the run.
            self.con.execute("DROP INDEX IF EXISTS idx_download_path")
            self.con.execute("CREATE UNIQUE INDEX idx_download_path "
                             "ON download(local_path) WHERE status <> 'duplicate'")
            n = self.prune_duplicate_assets()
            if n:
                self.notes.append(
                    f"cache: dropped {n} duplicate child-asset row(s) "
                    "(same parent, same MD5, two Amazon ids)")
        if v < 3:
            # v3: remember nodes that have disappeared from Amazon (trashed or
            # deleted) so they are not downloaded from a stale cache.
            cols = {r["name"] for r in self.con.execute("PRAGMA table_info(node)")}
            if "gone_utc" not in cols:
                self.con.execute("ALTER TABLE node ADD COLUMN gone_utc TEXT")
        if v < 4:
            # v4: the model read from inside a downloaded video (Amazon's API has
            # none for video), so re-scans keep filing that clip by its device.
            cols = {r["name"] for r in self.con.execute("PRAGMA table_info(node)")}
            if "file_model" not in cols:
                self.con.execute("ALTER TABLE node ADD COLUMN file_model TEXT")
        self.con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def prune_duplicate_assets(self) -> int:
        """
        Drop cached child-asset rows that duplicate a sibling byte for byte.

        Amazon lists some Live Photo motion components twice (two asset ids, one
        md5), and both file to one destination name. The scanner now keeps only
        one; this clears twins cached before that. Node rows are a cache, so the
        row can always be rebuilt by `apltr scan` -- which will keep just one.
        """
        cur = self.con.execute(
            "DELETE FROM node WHERE node_id IN ("
            "  SELECT node_id FROM ("
            "    SELECT n.node_id, ROW_NUMBER() OVER ("
            "      PARTITION BY n.parent_node_id, n.asset_type, n.md5, n.size"
            "      ORDER BY (n.node_id IN (SELECT node_id FROM download)) DESC,"
            "               n.node_id) rn"
            "    FROM node n"
            "    WHERE n.asset_type IS NOT NULL AND n.parent_node_id IS NOT NULL"
            "  ) WHERE rn > 1)")
        return cur.rowcount or 0

    def close(self) -> None:
        self.con.close()

    # ---------------- nodes ----------------

    def upsert_node(self, rec: dict[str, Any], *, seen_utc: str | None = None) -> None:
        rec = dict(rec)
        rec.setdefault("first_seen_utc", seen_utc or _now())
        rec["last_seen_utc"] = seen_utc or _now()
        rec["gone_utc"] = None                 # seen again -> not gone
        cols = ",".join(rec)
        ph = ",".join(f":{k}" for k in rec)
        upd = ",".join(f"{k}=excluded.{k}" for k in rec if k != "first_seen_utc")
        self.con.execute(
            f"INSERT INTO node ({cols}) VALUES ({ph}) "
            f"ON CONFLICT(node_id) DO UPDATE SET {upd}", rec)

    def nodes_between(self, lo: str, hi: str, *,
                      include_gone: bool = False) -> list[sqlite3.Row]:
        """
        Inclusive local-date window on capture_local (YYYY-MM-DD prefixes).

        Nodes no longer in Amazon are excluded unless include_gone -- `verify`
        still wants them, because their files may well be on disk.
        """
        gone = "" if include_gone else "AND gone_utc IS NULL "
        return self.con.execute(
            "SELECT * FROM node WHERE substr(capture_local,1,10) BETWEEN ? AND ? "
            f"{gone}ORDER BY capture_local, name", (lo, hi)).fetchall()

    def mark_unseen_gone(self, utc_lo: str, utc_hi: str, scan_started: str) -> int:
        """
        After a COMPLETE scan whose server-side filter was contentDate in
        [utc_lo, utc_hi], flag every cached node in that contentDate range that the
        scan did not return (last_seen_utc older than the scan) as gone, plus the
        Live Photo assets of any such parent. Call only when the enumeration was
        verified complete -- otherwise a short page would hide real files.

        Comparison is on the first 19 chars (YYYY-MM-DDTHH:MM:SS) so Amazon's
        optional milliseconds cannot skew the string ordering.
        """
        now = _now()
        n = self.con.execute(
            "UPDATE node SET gone_utc=? WHERE gone_utc IS NULL AND last_seen_utc < ? "
            "AND substr(content_date_utc,1,19) BETWEEN ? AND ?",
            (now, scan_started, utc_lo[:19], utc_hi[:19])).rowcount or 0
        n += self.con.execute(
            "UPDATE node SET gone_utc=? WHERE gone_utc IS NULL AND last_seen_utc < ? "
            "AND parent_node_id IN (SELECT node_id FROM node WHERE gone_utc IS NOT NULL)",
            (now, scan_started)).rowcount or 0
        return n

    def file_model(self, node_id: str) -> str | None:
        """Model previously read from this node's downloaded file, if any."""
        r = self.con.execute("SELECT file_model FROM node WHERE node_id=?",
                             (node_id,)).fetchone()
        return r["file_model"] if r and r["file_model"] else None

    def set_file_model(self, node_id: str, model: str, folder: str | None,
                       owner: str | None) -> None:
        """Record a model read from the file, and file the node by it."""
        if folder:
            self.con.execute(
                "UPDATE node SET file_model=?, camera_model=?, model_folder=?, owner=?, "
                "filing_reason='file_model' WHERE node_id=?",
                (model, model, folder, owner, node_id))
        else:
            self.con.execute("UPDATE node SET file_model=? WHERE node_id=?",
                             (model, node_id))

    def node_count(self) -> int:
        return self.con.execute("SELECT COUNT(*) c FROM node").fetchone()["c"]

    # ---------------- downloads ----------------

    def download_row(self, node_id: str) -> sqlite3.Row | None:
        return self.con.execute(
            "SELECT * FROM download WHERE node_id=?", (node_id,)).fetchone()

    def mark(self, node_id: str, local_path: str, status: str, *, nbytes: int | None = None,
             md5_actual: str | None = None, error: str | None = None) -> None:
        self.con.execute(
            "INSERT INTO download (node_id,local_path,status,bytes,md5_actual,attempts,"
            "last_error,completed_utc) VALUES (?,?,?,?,?,1,?,?) "
            "ON CONFLICT(node_id) DO UPDATE SET local_path=excluded.local_path,"
            "status=excluded.status,bytes=excluded.bytes,md5_actual=excluded.md5_actual,"
            "attempts=download.attempts+1,last_error=excluded.last_error,"
            "completed_utc=excluded.completed_utc",
            (node_id, local_path, status, nbytes, md5_actual, error,
             _now() if status == "complete" else None))

    def path_owner(self, local_path: str, node_id: str) -> str | None:
        """The node id that owns `local_path` in the ledger, if it is not this one."""
        r = self.con.execute(
            "SELECT node_id FROM download WHERE local_path=? AND status <> 'duplicate'",
            (local_path,)).fetchone()
        return r["node_id"] if r and r["node_id"] != node_id else None

    def settled_ids(self) -> set[str]:
        """Nodes needing no further download -- see SETTLED."""
        ph = ",".join("?" * len(SETTLED))
        return {r["node_id"] for r in self.con.execute(
            f"SELECT node_id FROM download WHERE status IN ({ph})", SETTLED)}

    def unsettled_between(self, lo: str, hi: str) -> list[sqlite3.Row]:
        """Cached, still-in-Amazon nodes in the window with nothing on disk yet."""
        ph = ",".join("?" * len(SETTLED))
        return self.con.execute(
            "SELECT n.* FROM node n LEFT JOIN download d ON d.node_id = n.node_id "
            "WHERE substr(n.capture_local,1,10) BETWEEN ? AND ? "
            "AND n.gone_utc IS NULL "
            f"AND (d.status IS NULL OR d.status NOT IN ({ph})) "
            "ORDER BY n.capture_local, n.name", (lo, hi, *SETTLED)).fetchall()

    # ---------------- scan coverage ----------------

    def scanned_days(self) -> set[date]:
        """
        Local dates a scan has actually asked Amazon about.

        Only scans that finished cleanly count. A node can be cached for a date
        that was never scanned -- its filing date comes from EXIF, which can sit
        far from the UTC contentDate a scan filters on -- so the presence of
        cached nodes proves nothing about coverage.
        """
        days: set[date] = set()
        for r in self.con.execute(
                "SELECT date_from, date_to FROM run WHERE command='scan' "
                "AND outcome='ok' AND date_from IS NOT NULL AND date_to IS NOT NULL"):
            try:
                cur, last = (date.fromisoformat(r["date_from"]),
                             date.fromisoformat(r["date_to"]))
            except ValueError:
                continue
            while cur <= last:
                days.add(cur)
                cur += timedelta(days=1)
        return days

    def scan_gaps(self, lo: str, hi: str) -> list[tuple[str, str]]:
        """Never-scanned sub-ranges of [lo, hi] inclusive, merged and in order."""
        covered = self.scanned_days()
        gaps: list[list[date]] = []
        cur, last = date.fromisoformat(lo), date.fromisoformat(hi)
        while cur <= last:
            if cur not in covered:
                if gaps and gaps[-1][1] == cur - timedelta(days=1):
                    gaps[-1][1] = cur
                else:
                    gaps.append([cur, cur])
            cur += timedelta(days=1)
        return [(a.isoformat(), b.isoformat()) for a, b in gaps]

    def earliest_cached_day(self) -> str | None:
        r = self.con.execute(
            "SELECT MIN(substr(capture_local,1,10)) d FROM node").fetchone()
        return r["d"] if r and r["d"] else None

    # ---------------- runs ----------------

    def start_run(self, command: str, date_from: str | None, date_to: str | None) -> str:
        rid = uuid.uuid4().hex[:12]
        self.con.execute(
            "INSERT INTO run (run_id,command,date_from,date_to,started_utc) "
            "VALUES (?,?,?,?,?)", (rid, command, date_from, date_to, _now()))
        return rid

    def finish_run(self, rid: str, outcome: str, ok: int, failed: int,
                   skipped: int, nbytes: int) -> None:
        self.con.execute(
            "UPDATE run SET finished_utc=?,outcome=?,files_ok=?,files_failed=?,"
            "files_skipped=?,bytes_total=? WHERE run_id=?",
            (_now(), outcome, ok, failed, skipped, nbytes, rid))
