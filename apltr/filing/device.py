"""
Device filing: EXIF camera model -> top-level folder name.

The folder is a TRANSCRIPTION of recorded metadata, not an inference, so an
unknown model cannot be misfiled -- it gets its own folder and is flagged.
Only the total absence of a model forces a file into _Unsorted/.
"""
from __future__ import annotations
import re
from dataclasses import dataclass

_KEEP = re.compile(r"[^A-Za-z0-9._-]+")
_COLLAPSE = re.compile(r"([._-])\1+")
MAX_LEN = 64


@dataclass(frozen=True)
class Filing:
    model_folder: str | None     # None -> _Unsorted
    owner: str | None            # reporting only
    reason: str


def normalise(model: str | None, aliases: dict[str, str] | None = None) -> str | None:
    """
    Deterministic and stable: the same model string always yields the same folder,
    so re-runs never create a second folder for one phone. Changing these rules is
    a breaking change -- it would split an existing tree.
    """
    if not model:
        return None
    raw = model.strip()
    if not raw:
        return None
    if aliases:
        low = raw.lower()
        for k, v in aliases.items():
            if k.strip().lower() == low:
                return v
    s = _KEEP.sub("", raw.replace(" ", ""))
    s = _COLLAPSE.sub(r"\1", s).strip("._-")[:MAX_LEN]
    return s or None


def check_collisions(models: list[str], aliases: dict[str, str]) -> list[tuple[str, str, str]]:
    """Two different model strings normalising to one folder is an error, never a merge."""
    seen: dict[str, str] = {}
    clashes = []
    for m in models:
        f = normalise(m, aliases)
        if f is None:
            continue
        if f in seen and seen[f] != m:
            clashes.append((seen[f], m, f))
        seen.setdefault(f, m)
    return clashes


def file_from_video(file_model: str | None, aliases: dict[str, str],
                    owners_lookup) -> Filing | None:
    """
    Filing for a video from the model recorded INSIDE the downloaded file
    (com.apple.quicktime.model; see util/qtmeta.py). Amazon's API carries no model
    for video, so this is the only source for standalone clips. Same normalisation
    and aliases as stills, so "iPhone 15 Pro" lands in the same folder either way.
    Reason `file_model`. None if the file has no usable model.
    """
    folder = normalise(file_model, aliases)
    if not folder:
        return None
    return Filing(folder, owners_lookup(file_model), "file_model")


def file_node(camera_model: str | None, media_kind: str, aliases: dict[str, str],
              owners_lookup, *, is_live_asset: bool = False,
              parent_folder: str | None = None,
              parent_owner: str | None = None) -> Filing:
    """
    Resolution order (see SPEC 6.3), from Amazon's metadata alone. There is no
    video.model rule: that field does not exist on Amazon video metadata. A clip
    that ends here as `video_no_model` is attributed AFTER download from the model
    inside the file (file_from_video) -- see cli.sync and SPEC 6.3 rule 3.
    """
    if is_live_asset:
        # Exact parent-child link, not a heuristic: the motion file IS part of the
        # still's node. Inherits unconditionally.
        return Filing(parent_folder, parent_owner, "live_asset_inherit")

    folder = normalise(camera_model, aliases)
    if folder:
        return Filing(folder, owners_lookup(camera_model), "model_match")

    if camera_model and camera_model.strip():
        return Filing(None, None, "unnormalisable")
    if media_kind == "video":
        return Filing(None, None, "video_no_model")
    return Filing(None, None, "no_exif_model")
