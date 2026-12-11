"""
The API client must be read-only by construction. This is a safety property of the
whole tool, so it is asserted mechanically rather than trusted to review.
"""
import re
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[1] / "apltr" / "api" / "client.py"


def test_client_issues_no_mutating_http_verbs():
    src = CLIENT.read_text(encoding="utf-8")
    for verb in ("post", "put", "patch", "delete"):
        assert not re.search(rf"\.{verb}\s*\(", src, re.I), \
            f"api/client.py must never call .{verb}() -- the tool is read-only"
        assert not re.search(rf'["\']{verb.upper()}["\']', src), \
            f"api/client.py must never name the {verb.upper()} method"


def test_client_only_builds_get_requests():
    src = CLIENT.read_text(encoding="utf-8")
    for m in re.finditer(r'build_request\(\s*["\'](\w+)["\']', src):
        assert m.group(1) == "GET"
