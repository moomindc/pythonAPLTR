"""
PRD Q9: standalone videos are filed by the device model recorded INSIDE the file,
because Amazon's API carries none for video. Parser checked against synthetic
boxes here, and against 600+ real iPhone clips during development (2026-12-11:
every .MOV that carried com.apple.quicktime.model was read correctly; clips with
no model -- edited exports, WhatsApp MP4s -- correctly returned None).
"""
from __future__ import annotations

import hashlib
import struct

from apltr.index.store import Store
from apltr.util.qtmeta import video_model

from test_completeness import _files, env  # noqa: F401  (pytest fixture)


def box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def mdta(**pairs: str) -> bytes:
    """moov/meta in Apple's layout: hdlr + keys + ilst(index -> data)."""
    names = list(pairs)
    keys = struct.pack(">II", 0, len(names)) + b"".join(
        box(b"mdta", n.encode()) for n in names)
    ilst = b"".join(
        box(struct.pack(">I", i + 1),
            box(b"data", struct.pack(">II", 1, 0) + pairs[n].encode()))
        for i, n in enumerate(names))
    return box(b"meta", box(b"hdlr", b"\0" * 24) + box(b"keys", keys) + box(b"ilst", ilst))


def movie(moov_children: bytes, mdat: bytes = b"\0" * 64, moov_last: bool = True) -> bytes:
    ftyp = box(b"ftyp", b"qt  \0\0\0\0qt  ")
    moov = box(b"moov", box(b"mvhd", b"\0" * 100) + moov_children)
    m = box(b"mdat", mdat)
    return ftyp + (m + moov if moov_last else moov + m)


KEY = "com.apple.quicktime."


def test_reads_apple_model(tmp_path):
    f = tmp_path / "a.mov"
    f.write_bytes(movie(mdta(**{KEY + "make": "Apple", KEY + "model": "iPhone 15 Pro",
                                KEY + "software": "18.1"})))
    assert video_model(f) == "iPhone 15 Pro"


def test_moov_after_a_large_mdat_is_found_by_seeking(tmp_path):
    f = tmp_path / "a.mov"
    f.write_bytes(movie(mdta(**{KEY + "model": "iPhone 14"}), mdat=b"\0" * (3 << 20)))
    assert video_model(f) == "iPhone 14"


def test_moov_first_layout(tmp_path):
    f = tmp_path / "a.mp4"
    f.write_bytes(movie(mdta(**{KEY + "model": "iPhone 14"}), moov_last=False))
    assert video_model(f) == "iPhone 14"


def test_android_key(tmp_path):
    f = tmp_path / "a.mp4"
    f.write_bytes(movie(mdta(**{"com.android.manufacturer": "Google",
                                "com.android.model": "Pixel 8"})))
    assert video_model(f) == "Pixel 8"


def test_classic_udta_model(tmp_path):
    f = tmp_path / "a.mov"
    txt = b"Canon EOS 700D"
    udta = box(b"udta", box(b"\xa9mod", struct.pack(">HH", len(txt), 0) + txt))
    f.write_bytes(movie(udta))
    assert video_model(f) == "Canon EOS 700D"


def test_no_model_and_garbage_return_none(tmp_path):
    f = tmp_path / "a.mov"
    f.write_bytes(movie(box(b"udta", box(b"\xa9swr", b"\0\4\0\0x264"))))
    assert video_model(f) is None
    f.write_bytes(b"not a movie at all")
    assert video_model(f) is None
    f.write_bytes(struct.pack(">I", 999999) + b"moov")      # truncated
    assert video_model(f) is None


# ----------------------------------------------------------------- end to end

def _video(nid: str, day: str, body: bytes):
    return {
        "id": nid, "name": f"{day}_18-00-00_{nid}.mov", "kind": "FILE",
        "status": "AVAILABLE", "ownerId": "OWNER",
        "contentProperties": {
            "contentType": "video/quicktime", "extension": "mov", "size": len(body),
            "md5": hashlib.md5(body).hexdigest(), "contentDate": f"{day}T18:00:00.000Z",
            "video": {"creationDate": f"{day}T17:00:00.000Z"},
        },
    }


def test_standalone_clip_is_filed_by_the_model_inside_it(env):  # noqa: F811
    fake, root, run = env
    dan = movie(mdta(**{KEY + "model": "iPhone 15 Pro"}))
    dawn = movie(mdta(**{KEY + "model": "iPhone 14"}))
    anon = movie(b"")                                           # e.g. a WhatsApp clip
    for nid, body in (("v1", dan), ("v2", dawn), ("v3", anon)):
        fake.add(_video(nid, "2026-05-01", body), body)

    r = run("sync", "--from", "2026-05-01", "--to", "2026-05-01")
    assert r.exit_code == 0, r.output
    assert _files(root) == {
        "iPhone15Pro/2026/2026-05-01/2026-05-01_18-00-00_v1.mov",
        "iPhone14/2026/2026-05-01/2026-05-01_18-00-00_v2.mov",
        "_Unsorted/2026/2026-05-01/2026-05-01_18-00-00_v3.mov",
        "_Unsorted/_why.csv",
    }
    why = (root / "_Unsorted" / "_why.csv").read_text(encoding="utf-8")
    assert "v3" in why and "v1" not in why
    assert not any((root / "_apltr" / "staging").iterdir())     # no .part left

    # A re-scan must not "un-file" the clip, and nothing is fetched again.
    fake.downloads.clear()
    r = run("sync", "--from", "2026-05-01", "--to", "2026-05-01")
    assert r.exit_code == 0 and fake.downloads == []
    s = Store(root.parent / ".apltr" / "state.db")
    row = {x["node_id"]: x for x in s.nodes_between("2026-05-01", "2026-05-01")}
    s.close()
    assert row["v1"]["model_folder"] == "iPhone15Pro"
    assert row["v1"]["filing_reason"] == "file_model"
    assert row["v3"]["model_folder"] is None


def test_clip_owner_comes_from_the_owner_map(env):  # noqa: F811
    fake, root, run = env
    cfg = root.parent / "apltr.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8")
                   + "models:\n  owners:\n    Dawn: ['iPhone 14']\n", encoding="utf-8")
    body = movie(mdta(**{KEY + "model": "iPhone 14"}))
    fake.add(_video("v", "2026-05-01", body), body)
    assert run("sync", "--from", "2026-05-01", "--to", "2026-05-01").exit_code == 0
    r = run("plan", "--from", "2026-05-01", "--to", "2026-05-01")
    assert "iPhone14" in r.output and "Dawn" in r.output
