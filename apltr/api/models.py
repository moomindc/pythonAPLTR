"""
Node models. Field names VERIFIED against 621 real nodes on 2026-12-05.

extra="allow" throughout: an Amazon schema addition must never break a run.
"""
from __future__ import annotations
from pydantic import BaseModel, ConfigDict


class _Loose(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class ImageProps(_Loose):
    make: str | None = None
    model: str | None = None                 # <-- THE filing key
    dateTimeOriginal: str | None = None      # local wall-clock, 95.9% present
    dateTimeDigitized: str | None = None
    contentIdentifier: str | None = None     # Apple Live Photo UUID (see livephoto.py)
    width: int | None = None
    height: int | None = None


class VideoProps(_Loose):
    # NO make/model field exists on video nodes. Standalone clips are unattributable.
    duration: float | None = None            # present on only ~21% -- never gate on it
    creationDate: str | None = None
    width: int | None = None
    height: int | None = None
    videoCodec: str | None = None


class ContentProperties(_Loose):
    size: int | None = None
    md5: str | None = None                   # 100% populated in the Phase 0 sample
    contentType: str | None = None
    extension: str | None = None
    contentDate: str | None = None           # UTC
    version: int | None = None
    image: ImageProps | None = None
    video: VideoProps | None = None


class Node(_Loose):
    id: str
    name: str | None = None
    kind: str | None = None
    status: str | None = None
    createdDate: str | None = None
    modifiedDate: str | None = None
    ownerId: str | None = None
    contentProperties: ContentProperties | None = None

    # ---- convenience ----
    @property
    def cp(self) -> ContentProperties:
        return self.contentProperties or ContentProperties()

    @property
    def media_kind(self) -> str:
        ct = self.cp.contentType or ""
        if ct.startswith("image/"):
            return "photo"
        if ct.startswith("video/"):
            return "video"
        return "other"

    @property
    def camera_model(self) -> str | None:
        img = self.cp.image
        return (img.model.strip() if img and img.model else None)

    @property
    def stem(self) -> str:
        n = self.name or ""
        return n.rsplit(".", 1)[0].upper() if "." in n else n.upper()
