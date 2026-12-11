from datetime import datetime
from pathlib import Path

from apltr.config import Config
from apltr.download.layout import PathClaims, dest_path, resolve_collision
from apltr.util.paths import is_synced, safe_name


def _cfg(tmp):
    c = Config()
    c.destination.root = Path(tmp)
    return c


def test_path_is_model_year_date_name(tmp_path):
    p = dest_path(_cfg(tmp_path), "iPhone15Pro",
                  datetime(2026, 11, 28, 19, 14, 10), "x.heic")
    assert p.relative_to(tmp_path).as_posix() == "iPhone15Pro/2026/2026-11-28/x.heic"


def test_no_model_goes_to_unsorted(tmp_path):
    p = dest_path(_cfg(tmp_path), None, datetime(2026, 11, 28), "s.png")
    assert p.relative_to(tmp_path).parts[0] == "_Unsorted"


def test_year_and_date_folders_never_disagree(tmp_path):
    """Both derive from one timestamp, so a New Year midnight cannot split them."""
    p = dest_path(_cfg(tmp_path), "m", datetime(2025, 12, 31, 23, 59, 59), "a.jpg")
    parts = p.relative_to(tmp_path).parts
    assert parts[1] == "2025" and parts[2] == "2025-12-31"


def test_illegal_windows_characters_replaced():
    assert safe_name('a<b>c:d"e|f?g*h.jpg') == "a_b_c_d_e_f_g_h.jpg"
    assert safe_name("") == "_unnamed"


def test_synced_folder_detection():
    assert is_synced(Path("C:/Users/x/OneDrive/Photos")) == "onedrive"
    assert is_synced(Path("C:/Users/x/Dropbox/Photos")) == "dropbox"
    assert is_synced(Path("D:/Photos")) is None


def test_collision_skips_identical_file(tmp_path):
    f = tmp_path / "a.heic"
    f.write_bytes(b"hello")
    path, action = resolve_collision(f, "md5-of-hello", 5, lambda p: "md5-of-hello")
    assert (path, action) == (f, "skip")


def test_collision_suffixes_a_different_file(tmp_path):
    f = tmp_path / "a.heic"
    f.write_bytes(b"different")
    path, action = resolve_collision(f, "wanted", 5, lambda p: "other")
    assert action == "write"
    assert path.name == "a (apltr-2).heic"


def test_fresh_path_is_written(tmp_path):
    f = tmp_path / "new.heic"
    assert resolve_collision(f, "m", 1, lambda p: "m") == (f, "write")


def test_motion_sits_beside_still_by_default(tmp_path):
    cfg = _cfg(tmp_path)
    cap = datetime(2026, 11, 28, 19, 14, 10)
    still = dest_path(cfg, "iPhone15Pro", cap, "a.heic")
    motion = dest_path(cfg, "iPhone15Pro", cap, "a.MOV", is_motion=True)
    assert still.parent == motion.parent


def test_motion_subfolder_separates_them(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.lightroom.motion_subfolder = "_Motion"
    cap = datetime(2026, 11, 28, 19, 14, 10)
    still = dest_path(cfg, "iPhone15Pro", cap, "a.heic")
    motion = dest_path(cfg, "iPhone15Pro", cap, "a.MOV", is_motion=True)
    assert motion.parent == still.parent / "_Motion"
    assert motion.name == "a.MOV"


def test_motion_subfolder_ignored_for_stills(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.lightroom.motion_subfolder = "_Motion"
    p = dest_path(cfg, "m", datetime(2026, 1, 1), "a.heic", is_motion=False)
    assert p.parent.name == "2026-01-01"


# ---- path reservation: two node ids, one destination file -------------------

def test_claim_makes_second_node_a_duplicate(tmp_path):
    """Amazon can list one motion asset twice; both resolve to the same name."""
    claims = PathClaims()
    f = tmp_path / "a.MOV"
    first = resolve_collision(f, "m", 5, lambda p: "m", claims=claims, node_id="A")
    second = resolve_collision(f, "m", 5, lambda p: "m", claims=claims, node_id="B")
    assert first == (f, "write")
    assert second == (f, "duplicate")


def test_claim_is_idempotent_for_its_owner(tmp_path):
    claims = PathClaims()
    f = tmp_path / "a.MOV"
    assert resolve_collision(f, "m", 5, lambda p: "m", claims=claims, node_id="A")         == resolve_collision(f, "m", 5, lambda p: "m", claims=claims, node_id="A")


def test_same_name_different_bytes_still_gets_a_suffix(tmp_path):
    claims = PathClaims()
    f = tmp_path / "a.MOV"
    resolve_collision(f, "m1", 5, lambda p: "m1", claims=claims, node_id="A")
    path, action = resolve_collision(f, "m2", 5, lambda p: "m2",
                                     claims=claims, node_id="B")
    assert action == "write"
    assert path.name == "a (apltr-2).MOV"


def test_existing_file_is_skipped_once_then_duplicated(tmp_path):
    claims = PathClaims()
    f = tmp_path / "a.MOV"
    f.write_bytes(b"hello")
    assert resolve_collision(f, "m", 5, lambda p: "m", claims=claims, node_id="A")         == (f, "skip")
    assert resolve_collision(f, "m", 5, lambda p: "m", claims=claims, node_id="B")         == (f, "duplicate")


def test_claims_are_case_insensitive(tmp_path):
    claims = PathClaims()
    resolve_collision(tmp_path / "A.MOV", "m", 5, lambda p: "m",
                      claims=claims, node_id="A")
    _, action = resolve_collision(tmp_path / "a.mov", "m", 5, lambda p: "m",
                                  claims=claims, node_id="B")
    assert action == "duplicate"


def test_claims_report_the_owner(tmp_path):
    claims = PathClaims()
    f = tmp_path / "a.MOV"
    resolve_collision(f, "m", 5, lambda p: "m", claims=claims, node_id="A")
    assert claims.owner(f) == "A"
    assert claims.owner(tmp_path / "other.MOV") is None
