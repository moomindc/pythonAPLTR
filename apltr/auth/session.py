"""
Authenticated httpx client.

Phase 0 F-1: cookies alone return 401 on EVERY route. Two headers are also
required. x-amz-clouddrive-appid is the Photos web app's public client id --
the same for every customer, not a secret.
"""
from __future__ import annotations
import httpx

from .cookies import CookieJar

# base64("amzn1.application.29e2e6b81d1748cab1f38040dff22dbf")
CLOUDDRIVE_APPID = (
    "YW16bjEuYXBwbGljYXRpb24uMjllMmU2YjgxZDE3NDhjYWIxZjM4MDQwZGZmMjJkYmY"
)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:161.0) "
    "Gecko/20100101 Firefox/161.0"
)
BASE = {"uk": "https://www.amazon.co.uk", "us": "https://www.amazon.com"}


class SessionExpired(RuntimeError):
    """401/403 from Amazon. Re-login in Firefox; the run stays resumable."""


def build_client(jar: CookieJar, region: str = "uk",
                 timeout: float = 60.0) -> httpx.Client:
    origin = BASE.get(region, BASE["uk"])
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "en-GB",
        "Referer": f"{origin}/",
        "Origin": origin,
        "X-Requested-With": "XMLHttpRequest",
        "x-amz-clouddrive-appid": CLOUDDRIVE_APPID,
        "x-amzn-SessionId": jar.session_id,
        "Cookie": jar.header(),
        # Binary payloads must not be transport-re-encoded.
        "Accept-Encoding": "gzip, deflate",
    }
    return httpx.Client(
        base_url=origin,
        headers=headers,
        timeout=httpx.Timeout(timeout, connect=20.0),
        follow_redirects=True,
        limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
    )
