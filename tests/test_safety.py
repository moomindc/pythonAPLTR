"""Local safety: paths stay inside the root, nothing is overwritten, config is strict,
and the Firefox cookie reader sees fresh logins and only Amazon's cookies."""
from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest

from apltr.auth import cookies as ck
from apltr.auth.session import SessionExpired
from apltr.config import Config
from apltr.download import fetcher
from apltr.download.layout import dest_path
from apltr.util.paths import safe_name


@pytest.mark.parametrize("name", ["../../evil.jpg", "..\\..\\evil.jpg", "a/b.jpg",
                                  "..", ".", "C:\\Windows\\x.jpg"])
def test_amazon_names_cannot_escape_the_destination(tmp_path, name):
    c = Config()
    c.destination.root = tmp_path
    p = dest_path(c, "iPhone14", datetime(2026, 3, 14), name)
    assert p.parent == tmp_path / "iPhone14" / "2026" / "2026-03-14"


def test_windows_device_names_are_defused():
    assert safe_name("NUL.jpg") == "_NUL.jpg"
    assert safe_name("com1") == "_com1"
    assert safe_name("2026-03-14_12-00-00_000.heic") == "2026-03-14_12-00-00_000.heic"


class _Resp:
    def __init__(self, body):
        self.body = body

    def iter_bytes(self, n):
        yield self.body

    def close(self):
        pass


class _Api:
    def __init__(self, body=b"x", exc=None):
        self.body, self.exc = body, exc

    def content_stream_by_id(self, node_id, owner_id=None):
        if self.exc:
            raise self.exc
        return _Resp(self.body)


def test_expired_session_propagates_instead_of_failing_each_file(tmp_path):
    with pytest.raises(SessionExpired):
        fetcher.fetch_one(_Api(exc=SessionExpired("401")), "n", None,
                          tmp_path / "a.jpg", "", 1)
    assert list(tmp_path.iterdir()) == []                  # no .part left behind


def test_never_overwrites_a_file_that_appeared_mid_download(tmp_path):
    dest = tmp_path / "a.jpg"

    class Sneaky(_Api):
        def content_stream_by_id(self, node_id, owner_id=None):
            dest.write_bytes(b"someone else's")
            return _Resp(b"x")

    r = fetcher.fetch_one(Sneaky(), "n", None, dest, "9dd4e461268c8034f5c8564e155c67a6", 1)
    assert r.status == "failed"
    assert dest.read_bytes() == b"someone else's"


def test_config_typo_is_an_error(tmp_path):
    f = tmp_path / "apltr.yaml"
    f.write_text("lightroom:\n  motion_subfoler: _Motion\n", encoding="utf-8")
    with pytest.raises(Exception, match="motion_subfoler"):
        Config.load(f)


def test_config_bad_timezone_and_region_are_errors(tmp_path):
    f = tmp_path / "apltr.yaml"
    f.write_text("timestamps:\n  local_timezone: Europe/Londn\n", encoding="utf-8")
    with pytest.raises(Exception, match="timezone"):
        Config.load(f)
    f.write_text("region: de\n", encoding="utf-8")
    with pytest.raises(Exception):
        Config.load(f)


def test_explicit_missing_config_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        Config.load(tmp_path / "nope.yaml")


def _firefox(tmp_path, rows, wal_rows=()):
    prof = tmp_path / "abc.default-release"
    prof.mkdir()
    con = sqlite3.connect(prof / "cookies.sqlite")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE moz_cookies (name TEXT, value TEXT, host TEXT)")
    con.executemany("INSERT INTO moz_cookies VALUES (?,?,?)", rows)
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.executemany("INSERT INTO moz_cookies VALUES (?,?,?)", wal_rows)
    con.commit()
    return prof, con           # keep `con` open so the -wal file is not merged


def test_cookies_read_includes_fresh_wal_and_excludes_lookalike_hosts(tmp_path):
    prof, con = _firefox(
        tmp_path,
        rows=[("session-id", "1", ".amazon.co.uk"),
              ("tracker", "t", "notamazon.co.uk")],
        wal_rows=[("at-acbuk", "fresh", ".amazon.co.uk"),
                  ("x-acbuk", "x", "www.amazon.co.uk")])
    try:
        assert (prof / "cookies.sqlite-wal").is_file()
        jar = ck.read_firefox("uk", profile=prof)
    finally:
        con.close()
    assert jar.cookies == {"session-id": "1", "at-acbuk": "fresh", "x-acbuk": "x"}
