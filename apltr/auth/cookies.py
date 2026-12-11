"""
Read Amazon cookies straight from the local Firefox profile.

Firefox stores cookies UNENCRYPTED in cookies.sqlite, so stdlib sqlite3 is enough:
no browser-cookie3, no DPAPI, and nothing for us to store. We read fresh on every
run, which means there is no credential of ours to expire, leak or manage.

(Chrome 127+ uses App-Bound Encryption, which browser_cookie3 cannot decrypt.
Firefox is deliberately the supported path.)

Cookie VALUES are never logged or printed anywhere in this package.
"""
from __future__ import annotations
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

# Cookies that carry authentication, per region. Phase 0 F-1.
AUTH_COOKIES = {
    "uk": ("session-id", "session-token", "at-acbuk", "sess-at-acbuk",
           "sst-acbuk", "ubid-acbuk", "x-acbuk"),
    "us": ("session-id", "session-token", "at-main", "sess-at-main",
           "sst-main", "ubid-main", "x-main"),
}
DOMAIN = {"uk": "amazon.co.uk", "us": "amazon.com"}


class AuthError(RuntimeError):
    pass


@dataclass
class CookieJar:
    cookies: dict[str, str]
    source: str

    @property
    def session_id(self) -> str:
        return self.cookies.get("session-id", "")

    def header(self) -> str:
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items())

    def names(self) -> list[str]:
        """Names only. Safe to print."""
        return sorted(self.cookies)

    def missing(self, region: str) -> list[str]:
        return [c for c in AUTH_COOKIES.get(region, ()) if c not in self.cookies]


def firefox_profiles() -> list[Path]:
    base = Path.home() / "AppData/Roaming/Mozilla/Firefox/Profiles"
    if not base.is_dir():
        base = Path.home() / ".mozilla/firefox"
    if not base.is_dir():
        return []
    found = [p for p in base.iterdir() if (p / "cookies.sqlite").is_file()]
    # Prefer the release profile, then most recently modified.
    found.sort(key=lambda p: ("default-release" not in p.name,
                              -(p / "cookies.sqlite").stat().st_mtime))
    return found


def read_firefox(region: str = "uk", profile: Path | None = None) -> CookieJar:
    profiles = [profile] if profile else firefox_profiles()
    if not profiles:
        raise AuthError(
            "No Firefox profile with cookies.sqlite found. Log in to Amazon Photos "
            "in Firefox, or pass --profile."
        )
    domain = DOMAIN.get(region, DOMAIN["uk"])
    last_err: Exception | None = None

    for prof in profiles:
        db = prof / "cookies.sqlite"
        # Firefox holds a lock while running; work on a private copy. The -wal
        # file MUST come too: Firefox writes in WAL mode, so a login made minutes
        # ago can live only in cookies.sqlite-wal. Copying the main file alone (or
        # opening it immutable) reads the PREVIOUS session and 401s even though
        # you have just logged in. The copy is deleted when the block exits.
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "cookies.sqlite"
            try:
                shutil.copy2(db, copy)
                for side in ("-wal", "-shm"):
                    src = db.with_name(db.name + side)
                    if src.is_file():
                        shutil.copy2(src, copy.with_name(copy.name + side))
                con = sqlite3.connect(copy)
                try:
                    # Exact domain or a true subdomain of it. A bare LIKE
                    # '%amazon.co.uk' would also match e.g. "notamazon.co.uk"
                    # and send that site's cookies to Amazon.
                    rows = con.execute(
                        "SELECT name, value FROM moz_cookies "
                        "WHERE host = ? OR host = ? OR host LIKE ?",
                        (domain, f".{domain}", f"%.{domain}"),
                    ).fetchall()
                finally:
                    con.close()
            except Exception as exc:          # locked, moved, schema change
                last_err = exc
                continue

        cookies = {n: v for n, v in rows if v}
        if cookies:
            return CookieJar(cookies=cookies, source=f"firefox:{prof.name}")

    raise AuthError(
        f"No {domain} cookies found in any Firefox profile"
        + (f" (last error: {last_err})" if last_err else "")
        + ". Log in to Amazon Photos in Firefox first."
    )
