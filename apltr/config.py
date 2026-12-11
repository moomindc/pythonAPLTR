"""
Configuration: one YAML file, validated.

Looked up as --config PATH, else ./apltr.yaml or ./apltr.yml in the CURRENT
directory. There is no environment-variable override. Unknown keys are an error
(extra="forbid") so a typo such as `motion_subfoler:` fails loudly instead of
being silently ignored.
"""
from __future__ import annotations
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

CONFIG_NAMES = ("apltr.yaml", "apltr.yml")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Destination(_Strict):
    root: Path = Path("D:/Photos/AmazonImport")
    date_folder_format: str = "%Y-%m-%d"      # decided: sorts chronologically
    unsorted_folder: str = "_Unsorted"
    allow_synced_destination: bool = False
    year_level: bool = True


class Models(_Strict):
    # Optional. Filing works with neither: an unseen model gets its own folder.
    aliases: dict[str, str] = Field(default_factory=dict)
    owners: dict[str, list[str]] = Field(default_factory=dict)

    def owner_of(self, model: str | None) -> str | None:
        if not model:
            return None
        low = model.strip().lower()
        for owner, models in self.owners.items():
            if any(m.strip().lower() == low for m in models):
                return owner
        return None

    @field_validator("owners")
    @classmethod
    def _disjoint(cls, v: dict[str, list[str]]) -> dict[str, list[str]]:
        seen: dict[str, str] = {}
        for owner, models in v.items():
            for m in models:
                k = m.strip().lower()
                if k in seen and seen[k] != owner:
                    raise ValueError(
                        f"model {m!r} is listed under both {seen[k]!r} and {owner!r}; "
                        "the owner report relies on models being disjoint"
                    )
                seen[k] = owner
        return v


class Media(_Strict):
    include_photos: bool = True
    include_videos: bool = True
    include_live_video: bool = True
    rename_qt_to_mov: bool = True     # Amazon says "qt"; Windows/Lightroom want .MOV


class Lightroom(_Strict):
    # "" -> motion files sit beside their still (default).
    # "_Motion" -> they go to a parallel subfolder so a Lightroom import of the
    # date folder picks up only stills. Files stay on disk and verifiable either way.
    motion_subfolder: str = ""


class Transfer(_Strict):
    max_workers: int = 4
    requests_per_second: float = 8.0
    chunk_size_bytes: int = 1 << 20
    verify_md5: bool = True


class Timestamps(_Strict):
    local_timezone: str = "Europe/London"

    @field_validator("local_timezone")
    @classmethod
    def _known_zone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except Exception as exc:
            raise ValueError(f"unknown timezone {v!r} (use an IANA name such as "
                             "'Europe/London'; on Windows the tzdata package "
                             "must be installed)") from exc
        return v


class Config(_Strict):
    region: Literal["uk", "us"] = "uk"
    destination: Destination = Field(default_factory=Destination)
    models: Models = Field(default_factory=Models)
    media: Media = Field(default_factory=Media)
    lightroom: Lightroom = Field(default_factory=Lightroom)
    transfer: Transfer = Field(default_factory=Transfer)
    timestamps: Timestamps = Field(default_factory=Timestamps)

    # Where this config came from (None = built-in defaults). Not a YAML key.
    source: Path | None = Field(default=None, exclude=True)

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        if path is not None and not Path(path).is_file():
            raise FileNotFoundError(f"config file not found: {path}")
        if path is None:
            for name in CONFIG_NAMES:
                if (p := Path(name)).is_file():
                    path = p
                    break
        if path is None:
            return cls()
        raw: dict[str, Any] = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        if "source" in raw:
            raise ValueError("'source' is not a configuration key")
        cfg = cls.model_validate(raw)
        cfg.source = Path(path).resolve()
        return cfg
