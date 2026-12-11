"""
Live Photo handling.

VERIFIED 2026-12-05: Amazon does NOT store a Live Photo as two sibling nodes.
The motion video is a CHILD ASSET of the still's node:

    parent  kind=FILE,  image/heic, childAssetTypeInfo=[{assetType:"LIVE_VIDEO"}]
      assets[0]  kind=ASSET, video/quicktime, ext "qt",
                 assetProperties.assetType="LIVE_VIDEO", own id/md5/size

So pairing is an EXACT parent-child relationship. The earlier spec's stem +
timestamp + duration heuristic is unnecessary and has been removed. Requesting
`asset=ALL` on /search is what returns the array.

The asset's own `name` duplicates the parent's (".heic"), so we derive the motion
filename from the parent's stem ourselves.

VERIFIED 2026-12-06: a still can carry the SAME motion component twice -- two
asset ids, identical md5 and size, createdDate seconds apart (a re-upload Amazon
never de-duplicated). Both would file to one destination filename, so
`live_assets` collapses byte-identical assets to one.
"""
from __future__ import annotations
from dataclasses import dataclass

from ..api.models import Node

LIVE_VIDEO = "LIVE_VIDEO"


@dataclass
class LiveAsset:
    asset_id: str
    parent_node_id: str
    parent_name: str
    content_type: str
    extension: str
    md5: str
    size: int
    content_date_utc: str | None
    owner_id: str | None
    created_utc: str | None = None


def has_live_video(node: Node) -> bool:
    for info in (getattr(node, "childAssetTypeInfo", None) or []):
        if isinstance(info, dict) and info.get("assetType") == LIVE_VIDEO:
            return True
    return False


def live_assets(node: Node) -> list[LiveAsset]:
    """
    Extract LIVE_VIDEO child assets from a still node.

    Byte-identical assets (same md5 and size) are the same recording listed more
    than once; we keep the one Amazon created first -- ties broken on asset id so
    the choice is stable across runs -- and drop the rest. Returned in the order
    the kept assets appeared.
    """
    out: list[LiveAsset] = []
    for raw in (getattr(node, "assets", None) or []):
        if not isinstance(raw, dict):
            continue
        atype = (raw.get("assetProperties") or {}).get("assetType")
        if atype != LIVE_VIDEO:
            continue
        cp = raw.get("contentProperties") or {}
        if not (raw.get("id") and cp.get("md5") and cp.get("size")):
            continue
        out.append(LiveAsset(
            asset_id=raw["id"],
            parent_node_id=node.id,
            parent_name=node.name or "",
            content_type=cp.get("contentType") or "video/quicktime",
            extension=(cp.get("extension") or "qt").lower(),
            md5=cp["md5"],
            size=int(cp["size"]),
            content_date_utc=cp.get("contentDate") or node.cp.contentDate,
            owner_id=raw.get("ownerId") or node.ownerId,
            created_utc=raw.get("createdDate"),
        ))
    return _dedupe(out)


def _dedupe(assets: list[LiveAsset]) -> list[LiveAsset]:
    keep: dict[tuple[str, int], LiveAsset] = {}
    for a in assets:
        key = (a.md5, a.size)
        cur = keep.get(key)
        if cur is None or _rank(a) < _rank(cur):
            keep[key] = a
    chosen = {id(a) for a in keep.values()}
    return [a for a in assets if id(a) in chosen]


def _rank(a: LiveAsset) -> tuple[str, str]:
    return (a.created_utc or "\uffff", a.asset_id)


def motion_filename(parent_name: str, extension: str, rename_qt_to_mov: bool) -> str:
    """
    Amazon reports QuickTime as `qt` and names the asset after its parent. `.qt` is
    a label, not a format -- the bytes are a standard QuickTime movie -- but Windows
    and Lightroom do not associate it, so we write `.MOV`. No bytes are altered.
    """
    stem = parent_name.rsplit(".", 1)[0] if "." in parent_name else parent_name
    ext = "MOV" if (rename_qt_to_mov and extension in ("qt", "mov")) else extension.upper()
    return f"{stem}.{ext}"
