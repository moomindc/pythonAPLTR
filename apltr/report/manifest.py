"""Per-run CSV manifests and the unsorted report."""
from __future__ import annotations
import csv
from pathlib import Path

COLUMNS = ["node_id", "name", "local_path", "camera_model", "model_folder", "owner",
           "filing_reason", "media_kind", "asset_type", "capture_local",
           "capture_source", "content_date_utc", "size", "md5_expected",
           "md5_actual", "parent_node_id", "status", "error"]


class Manifest:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(path, "w", newline="", encoding="utf-8")
        self.w = csv.DictWriter(self.fh, fieldnames=COLUMNS, extrasaction="ignore")
        self.w.writeheader()
        self.path = path

    def add(self, **row) -> None:
        self.w.writerow(row)
        self.fh.flush()

    def close(self) -> None:
        self.fh.close()


def write_unsorted_report(path: Path, rows) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = ["name", "filing_reason", "media_kind", "extension", "capture_local",
            "size", "node_id"]
    n = 0
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: r[c] for c in cols})
            n += 1
    return n
