"""
THE ONLY MODULE THAT KNOWS AMAZON'S API.

Everything here is reverse-engineered and unversioned; endpoint knowledge is
quarantined so a breakage is one file to fix. READ-ONLY BY CONSTRUCTION: this
module issues no POST/PUT/PATCH/DELETE, and a test asserts that.

Verified live 2026-12-05 -- see docs/PHASE0-FINDINGS.md.
"""
from __future__ import annotations
import re
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

import httpx
from tenacity import (retry, retry_if_exception_type, stop_after_attempt,
                      wait_exponential_jitter)

from ..auth.session import SessionExpired
from .models import Node

PAGE = 200

# The session cookies are attached to every request this client makes, so a URL
# we did not write ourselves (the discovered content host) must be an Amazon host
# before anything is sent to it. Defence in depth: the value arrives over TLS from
# Amazon, but a cookie must never be one bad JSON field away from a third party.
_TRUSTED_HOST = re.compile(
    r"(^|\.)(amazon\.(com|co\.uk|de|fr|it|es|ca|co\.jp|com\.au|in|nl|se|pl)"
    r"|amazonaws\.com)$", re.I)


def trusted_url(url: str) -> bool:
    """True only for https:// URLs on an Amazon-owned host."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and bool(_TRUSTED_HOST.search(parts.hostname or ""))


class ApiBreakage(RuntimeError):
    """Schema or endpoint no longer matches what this module expects."""


def _ms() -> int:
    return int(time.time() * 1000)


class Retryable(RuntimeError):
    pass


class AmazonPhotos:
    def __init__(self, client: httpx.Client):
        self.c = client
        self._content_url: str | None = None
        # Amazon's reported total for the last completed search(), or None if it
        # sent none (then completeness could not be checked). Shown by `scan`.
        self.last_count: int | None = None

    # ---------------- plumbing ----------------

    @retry(retry=retry_if_exception_type(Retryable),
           stop=stop_after_attempt(5),
           wait=wait_exponential_jitter(multiplier=2, max=32),
           reraise=True)
    def _get(self, url: str, params: dict[str, Any] | None = None,
             stream: bool = False, headers: dict[str, str] | None = None):
        try:
            if stream:
                req = self.c.build_request("GET", url, params=params, headers=headers)
                resp = self.c.send(req, stream=True)
            else:
                resp = self.c.get(url, params=params, headers=headers)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise Retryable(str(exc)) from exc

        if resp.status_code in (401, 403):
            if stream:
                resp.close()
            raise SessionExpired(
                f"HTTP {resp.status_code} from {url}. Log in to Amazon Photos in "
                "Firefox again, then re-run -- completed files are kept."
            )
        if resp.status_code == 429 or resp.status_code >= 500:
            retry_after = resp.headers.get("Retry-After")
            if stream:
                resp.close()
            if retry_after:
                try:
                    time.sleep(min(float(retry_after), 60))
                except ValueError:
                    pass
            raise Retryable(f"HTTP {resp.status_code} from {url}")
        if resp.status_code >= 400:
            body = "" if stream else resp.text[:300]
            if stream:
                resp.close()
            raise ApiBreakage(f"HTTP {resp.status_code} from {url}: {body}")
        return resp

    # ---------------- account ----------------

    def usage(self) -> dict:
        r = self._get("/drive/v1/account/usage",
                      {"resourceVersion": "V2", "ContentType": "JSON", "_": _ms()})
        return r.json()

    def endpoint(self) -> dict:
        r = self._get("/drive/v1/account/endpoint",
                      {"resourceVersion": "V2", "ContentType": "JSON", "_": _ms()})
        return r.json()

    def content_base(self) -> str:
        """
        Discovered content host, falling back to the metadata origin.

        An expired session is re-raised rather than masked by the fallback, and a
        discovered host that is not Amazon's is refused outright (see trusted_url).
        """
        if self._content_url is None:
            try:
                url = (self.endpoint() or {}).get("contentUrl") or ""
            except SessionExpired:
                raise
            except Exception:
                url = ""
            url = url.rstrip("/")
            if url and not trusted_url(url):
                raise ApiBreakage(f"refusing untrusted content host {url!r}")
            self._content_url = url or str(self.c.base_url).rstrip("/") + "/drive/v1"
        return self._content_url

    # ---------------- inventory ----------------

    def search(self, filters: str, limit: int = PAGE,
               sort_desc: bool = False) -> Iterator[Node]:
        """
        Paginated inventory. Sorted ASC by contentDate for stable paging while new
        uploads arrive (the app's own default is DESC, which is not stable).

        COMPLETENESS IS CHECKED, NOT ASSUMED. Amazon reports the total number of
        matches as `count` on every page. If paging ends having delivered fewer
        distinct nodes than that, or the total changes mid-scan (an upload or
        deletion shifted the offsets), ApiBreakage is raised. The caller then does
        NOT credit the window as scanned, so a short enumeration can never pass as a
        complete one -- the failure mode that would silently miss photos.
        """
        order = "DESC" if sort_desc else "ASC"
        self.last_count = None
        offset, token = 0, None
        seen: set[str] = set()
        expected: int | None = None
        while True:
            params: dict[str, Any] = {
                "asset": "ALL",
                "filters": filters,
                "limit": limit,
                "searchContext": "customer",
                "sort": f"['contentProperties.contentDate {order}']",
                "resourceVersion": "V2",
                "ContentType": "JSON",
                "_": _ms(),
            }
            if token:
                params["startToken"] = token
            else:
                params["offset"] = offset

            data = self._get("/drive/v1/search", params).json()
            if not isinstance(data, dict) or "data" not in data:
                raise ApiBreakage(
                    f"/search returned unexpected shape: keys={list(data)[:10]}")

            count = data.get("count")
            if isinstance(count, int):
                if expected is None:
                    expected = count
                elif count != expected:
                    raise ApiBreakage(
                        f"library changed during the scan (Amazon reported {expected} "
                        f"matches, now {count}). Re-run; nothing was lost.")

            batch = data.get("data") or []
            for raw in batch:
                try:
                    node = Node.model_validate(raw)
                except Exception as exc:
                    raise ApiBreakage(f"node failed validation: {exc}") from exc
                if node.id in seen:
                    continue            # page overlap; already yielded
                seen.add(node.id)
                yield node

            token = data.get("nextToken")
            offset += len(batch)
            if not batch or (not token and len(batch) < limit):
                break
            if len(seen) > 500_000:                # runaway guard -- fail, never truncate
                raise ApiBreakage("more than 500,000 nodes in one window; "
                                  "pagination is not terminating")

        if expected is not None and len(seen) < expected:
            raise ApiBreakage(
                f"incomplete enumeration: Amazon reported {expected} matches but "
                f"returned {len(seen)}. The window was NOT marked as scanned; re-run.")
        self.last_count = expected

    # ---------------- content ----------------

    def content_stream_by_id(self, node_id: str, owner_id: str | None = None):
        """
        Original bytes for any node id -- a FILE or a child ASSET (Live Photo motion
        components are ASSET nodes with their own ids; see filing/livephoto.py).
        """
        params: dict[str, Any] = {"download": "true"}
        if owner_id:
            params["ownerId"] = owner_id
        url = f"{self.content_base()}/nodes/{node_id}/content"
        return self._get(url, params, stream=True,
                         headers={"Accept": "*/*", "Accept-Encoding": "identity"})
