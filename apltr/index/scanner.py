"""
Enumerate the library into the node cache.

Each Amazon FILE node becomes one row. Live Photo motion components are CHILD
ASSETS of their still, so they become additional rows carrying parent_node_id and
asset_type=LIVE_VIDEO -- they inherit the parent's model folder exactly.
"""
from __future__ import annotations
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from ..api import filters as F
from ..api.client import AmazonPhotos, ApiBreakage
from ..config import Config
from ..filing import livephoto
from ..filing.device import file_from_video, file_node
from ..index.store import Store
from ..util.timestamps import parse_utc, resolve_capture_local


@dataclass
class ScanStats:
    files: int = 0
    live_assets: int = 0
    # Nodes Amazon returned but that cannot be downloaded or verified (no md5 or
    # size). NOT downloaded -- surfaced so they are never missed silently.
    skipped_no_md5: int = 0
    # Stills that advertise a LIVE_VIDEO child (childAssetTypeInfo) but whose
    # `assets` array yielded none: motion Amazon says exists but did not list.
    live_missing: int = 0
    # Nodes whose local capture day is more than the query pad away from the UTC
    # contentDate. Such a node can be missed by a scan of its capture day; the
    # 1-day pad makes this impossible for real timezones, so non-zero = look.
    drifted: list[str] = field(default_factory=list)
    # Cached nodes in this window that the (complete) scan no longer returned.
    gone: int = 0
    # Amazon's own total for the query, checked against what arrived; None if
    # Amazon did not report one (the completeness check could not run).
    amazon_count: int | None = None
    models: dict[str, int] | None = None


def _row(node_id: str, name: str, cp, media_kind: str, filing, capture, source,
         raw: dict, *, parent_node_id=None, asset_type=None, owner_id=None,
         camera_make=None, camera_model=None, content_identifier=None,
         video_duration=None) -> dict:
    return {
        "node_id": node_id, "name": name,
        "content_type": cp.get("contentType"), "extension": (cp.get("extension") or "").lower(),
        "size": int(cp.get("size") or 0), "md5": cp.get("md5") or "",
        "content_date_utc": cp.get("contentDate") or "",
        "capture_local": capture.isoformat(timespec="seconds"), "capture_source": source,
        "camera_make": camera_make, "camera_model": camera_model,
        "media_kind": media_kind, "video_duration": video_duration,
        "model_folder": filing.model_folder, "owner": filing.owner,
        "filing_reason": filing.reason, "parent_node_id": parent_node_id,
        "asset_type": asset_type, "content_identifier": content_identifier,
        "owner_id": owner_id, "raw_json": json.dumps(raw)[:200000],
    }


def scan(api: AmazonPhotos, store: Store, cfg: Config,
         start: date, end_exclusive: date, progress=None) -> ScanStats:
    flt = F.build(photos=cfg.media.include_photos, videos=cfg.media.include_videos,
                  start=start, end_exclusive=end_exclusive)
    stats = ScanStats(models={})
    tz = cfg.timestamps.local_timezone
    aliases, owner_of = cfg.models.aliases, cfg.models.owner_of
    # Every row written by this scan is stamped with the scan's start time, so
    # afterwards "not seen by this scan" is exactly last_seen_utc < scan_started.
    scan_started = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    seen = scan_started

    for node in api.search(flt):
        raw = node.model_dump(mode="json", exclude_none=False)
        cp = raw.get("contentProperties") or {}
        if not (cp.get("md5") and cp.get("size")):
            stats.skipped_no_md5 += 1
            continue

        img = cp.get("image") or {}
        vid = cp.get("video") or {}
        model = (img.get("model") or "").strip() or None
        try:
            capture, source = resolve_capture_local(
                img.get("dateTimeOriginal"), img.get("dateTimeDigitized"),
                cp.get("contentDate"), raw.get("createdDate"), tz,
                location=img.get("location") or vid.get("location"),
                media_kind=node.media_kind,
                video_creation_date_utc=vid.get("creationDate"))
        except ValueError as exc:
            # Fail the scan (so the window is not credited) rather than skip a file.
            raise ApiBreakage(f"node {node.id} ({node.name}): {exc}") from exc

        if (cd := parse_utc(cp.get("contentDate"))) is not None:
            drift = abs((capture - cd.replace(tzinfo=None)).total_seconds())
            if drift > F.PAD_DAYS * 24 * 3600:
                stats.drifted.append(f"{node.name} (captured {capture:%Y-%m-%d}, "
                                     f"contentDate {cp.get('contentDate')})")

        filing = file_node(model, node.media_kind, aliases, owner_of)
        file_model = None
        if filing.model_folder is None and node.media_kind == "video":
            # Amazon has no model for video; reuse the one read from the file
            # when it was downloaded, so a re-scan never "un-files" a clip.
            file_model = store.file_model(node.id)
            filing = file_from_video(file_model, aliases, owner_of) or filing
        store.upsert_node(_row(
            node.id, node.name or node.id, cp, node.media_kind, filing, capture, source,
            raw, owner_id=node.ownerId, camera_make=(img.get("make") or None),
            camera_model=model or file_model,
            content_identifier=img.get("contentIdentifier"),
            video_duration=vid.get("duration")), seen_utc=seen)
        stats.files += 1
        key = filing.model_folder or "(unsorted)"
        stats.models[key] = stats.models.get(key, 0) + 1

        # ---- Live Photo motion components (exact parent-child, not a guess) ----
        if cfg.media.include_live_video:
            assets = livephoto.live_assets(node)
            if not assets and livephoto.has_live_video(node):
                stats.live_missing += 1
            for asset in assets:
                a_cp = {"contentType": asset.content_type, "extension": asset.extension,
                        "size": asset.size, "md5": asset.md5,
                        "contentDate": asset.content_date_utc}
                a_filing = file_node(None, "video", aliases, owner_of,
                                     is_live_asset=True,
                                     parent_folder=filing.model_folder,
                                     parent_owner=filing.owner)
                a_model = None
                if a_filing.model_folder is None:
                    # Parent still had no model (rare): same file-model fallback.
                    a_model = store.file_model(asset.asset_id)
                    a_filing = file_from_video(a_model, aliases, owner_of) or a_filing
                a_name = livephoto.motion_filename(
                    asset.parent_name, asset.extension, cfg.media.rename_qt_to_mov)
                store.upsert_node(_row(
                    asset.asset_id, a_name, a_cp, "video", a_filing, capture,
                    f"{source}(from parent)", {"asset_of": node.id},
                    parent_node_id=asset.parent_node_id, asset_type="LIVE_VIDEO",
                    owner_id=asset.owner_id, camera_model=a_model), seen_utc=seen)
                stats.live_assets += 1

        if progress:
            progress(stats)

    # api.search() raises on a short or shifting enumeration, so reaching here
    # means Amazon's full result set for the window was received. Only then is it
    # safe to conclude that cached nodes it did not return have left Amazon --
    # and only if every media type was asked for, or the "missing" ones were
    # simply filtered out by config.
    stats.amazon_count = getattr(api, "last_count", None)
    m = cfg.media
    if m.include_photos and m.include_videos and m.include_live_video:
        lo, hi = F.utc_bounds(start, end_exclusive)
        stats.gone = store.mark_unseen_gone(lo, hi, scan_started)
    return stats
