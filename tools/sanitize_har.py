#!/usr/bin/env python3
"""
Sanitise an Amazon Photos HAR into a secrets-free Phase 0 report.

    python -I tools/sanitize_har.py C:/Users/Dan/Downloads/photos.har

Reads the HAR locally and prints a report containing NO credentials:
  * header NAMES only; values redacted (auth headers keep a 4-char type prefix)
  * cookie NAMES only, never values
  * query-string values redacted where the key looks sensitive
  * response bodies used only to compute AGGREGATES (model counts, md5 and
    dateTimeOriginal completeness, Live Photo pairing rate)
  * no GPS, no owner ids, no tokens, no full file listings

The HAR itself never leaves your machine. Delete it when you are done.
"""
import json, sys, re, collections
from pathlib import Path

SENSITIVE = re.compile(r"authoriz|token|cookie|session|csrf|secret|signature|"
                       r"api[-_]?key|password|credential|bearer|x-amz-security|"
                       r"customer[-_]?id|owner[-_]?id|account[-_]?id|device[-_]?id", re.I)
STATIC = re.compile(r"\.(js|css|png|jpe?g|gif|svg|woff2?|ttf|ico|webp|avif|mp4)(\?|$)", re.I)
AUTHISH = re.compile(r"authoriz|x-amz-access-token|x-amzn-token|bearer", re.I)


def redact(name: str, value: str) -> str:
    v = value or ""
    if not SENSITIVE.search(name):
        return v[:120]
    if AUTHISH.search(name):          # keep type prefix: "Atza" identifies an LWA token
        return f"<REDACTED {len(v)} chars, type prefix {v[:4]!r}>"
    return f"<REDACTED {len(v)} chars>"


def main(path: str) -> int:
    try:                                   # Windows consoles default to cp1252
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    har = json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
    entries = har.get("log", {}).get("entries", [])
    print(f"# HAR report\n\nSource entries: {len(entries)}\n")

    origins = collections.Counter()
    api, nodes = [], []

    for e in entries:
        req, res = e.get("request", {}), e.get("response", {})
        url = req.get("url", "")
        m = re.match(r"(https?://[^/]+)(/[^?]*)\??(.*)", url)
        if not m:
            continue
        origin, path_, query = m.groups()
        origins[origin] += 1
        if STATIC.search(path_):
            continue
        interesting = re.search(r"/(drive|api|graphql|photos|cdproxy)/", path_ + "/")
        if not interesting:
            continue

        hdrs = {h.get("name", "?"): redact(h.get("name", ""), h.get("value", ""))
                for h in req.get("headers", [])}
        cookie_names = sorted({c.get("name", "?") for c in req.get("cookies", [])})
        qs = {q.get("name", "?"): redact(q.get("name", ""), q.get("value", ""))
              for q in req.get("queryString", [])}

        api.append({
            "method": req.get("method"), "origin": origin, "path": path_,
            "status": res.get("status"), "mime": (res.get("content") or {}).get("mimeType", ""),
            "size": (res.get("content") or {}).get("size", 0),
            "headers": hdrs, "cookies": cookie_names, "query": qs,
        })

        body = (res.get("content") or {}).get("text") or ""
        if res.get("status") == 200 and "json" in ((res.get("content") or {}).get("mimeType") or ""):
            try:
                nodes.extend(harvest(json.loads(body)))
            except Exception:
                pass

    print("## Origins contacted\n")
    for o, c in origins.most_common():
        print(f"- `{o}` — {c} requests")

    print(f"\n## API requests ({len(api)})\n")
    by_status = collections.Counter(a["status"] for a in api)
    print("Status summary: " + ", ".join(f"**{s}** × {n}" for s, n in sorted(by_status.items(),
          key=lambda kv: -kv[1])) + "\n")

    seen = set()
    for a in api:
        key = (a["method"], a["path"], a["status"])
        if key in seen:
            continue
        seen.add(key)
        print(f"### {a['method']} {a['path']} → **{a['status']}**")
        print(f"- origin: `{a['origin']}`  ·  mime: `{a['mime']}`  ·  size: {a['size']}")
        if a["query"]:
            print("- query: " + ", ".join(f"`{k}={v}`" for k, v in a["query"].items())[:600])
        print(f"- cookies sent ({len(a['cookies'])}): " +
              (", ".join(f"`{c}`" for c in a["cookies"]) or "(none)"))
        print("- request headers:")
        for k, v in a["headers"].items():
            print(f"    - `{k}`: {v}")
        print()

    report_nodes(nodes)
    return 0


def harvest(obj, acc=None):
    """Recursively find objects that look like Amazon Drive nodes."""
    if acc is None:
        acc = []
    if isinstance(obj, dict):
        if "contentProperties" in obj and isinstance(obj.get("contentProperties"), dict):
            acc.append(obj)
        for v in obj.values():
            harvest(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            harvest(v, acc)
    return acc


def report_nodes(nodes):
    print("\n## Phase 0 inventory analysis\n")
    if not nodes:
        print("No node metadata found in any 200/JSON response. Either the inventory "
              "call did not succeed, or Firefox omitted response bodies "
              "(check 'Save All As HAR' included content).")
        return

    uniq = {n.get("id") or i: n for i, n in enumerate(nodes)}
    nodes = list(uniq.values())
    print(f"Unique nodes captured: **{len(nodes)}**\n")

    cp0 = nodes[0].get("contentProperties", {})
    print("### Observed schema\n")
    print(f"- node keys: `{','.join(sorted(nodes[0].keys()))}`")
    print(f"- contentProperties keys: `{','.join(sorted(cp0.keys()))}`")
    for sub in ("image", "video"):
        if isinstance(cp0.get(sub), dict):
            print(f"- contentProperties.{sub} keys: `{','.join(sorted(cp0[sub].keys()))}`")

    models, exts = collections.Counter(), collections.Counter()
    md5ok = dto = stills = vids = 0
    stems = collections.defaultdict(list)
    dates = []

    for n in nodes:
        cp = n.get("contentProperties") or {}
        img, vid = cp.get("image") or {}, cp.get("video") or {}
        models[(img.get("model") or vid.get("model") or "(none)").strip()] += 1
        exts[(cp.get("extension") or "?").lower()] += 1
        ct = cp.get("contentType") or ""
        if cp.get("md5"):
            md5ok += 1
        if cp.get("contentDate"):
            dates.append(cp["contentDate"])
        name = n.get("name") or ""
        stem = re.sub(r"\.[^.]+$", "", name).upper()
        if ct.startswith("image/"):
            stills += 1
            if img.get("dateTimeOriginal"):
                dto += 1
            if stem:
                stems[stem].append(("still", None, name))
        elif ct.startswith("video/"):
            vids += 1
            if stem:
                stems[stem].append(("motion", vid.get("duration"), name))

    pc = lambda a, b: f"{100*a/b:.1f}%" if b else "n/a"

    print("\n### Camera models (the folder list)\n")
    print("| files | EXIF model |\n|---|---|")
    for m, c in models.most_common():
        print(f"| {c} | `{m}` |")

    print(f"\n### Metadata completeness\n")
    print(f"- `md5` present: **{md5ok}/{len(nodes)}** ({pc(md5ok, len(nodes))})")
    print(f"- `image.dateTimeOriginal` present: **{dto}/{stills}** stills ({pc(dto, stills)})")
    print(f"- stills: {stills} · videos: {vids}")
    print(f"- extensions: {dict(exts)}")
    if dates:
        print(f"- contentDate range: {min(dates)} → {max(dates)}")

    paired = sum(1 for g in stems.values()
                 if any(k == "still" for k, _, _ in g)
                 and any(k == "motion" and d is not None and d <= 4.0 for k, d, _ in g))
    short = sum(1 for g in stems.values()
                for k, d, _ in g if k == "motion" and d is not None and d <= 4.0)
    print("\n### ⭐ Live Photo pairing (the decision gate)\n")
    print(f"- distinct filename stems: {len(stems)}")
    print(f"- stems with a still: {sum(1 for g in stems.values() if any(k=='still' for k,_,_ in g))}")
    print(f"- short videos (≤4s): {short}")
    print(f"- stems with still **and** short video: **{paired}**")
    print(f"- pairing rate vs stills: **{pc(paired, stills)}**")
    if not paired:
        print("\n**No pairs found** — Live Photo motion components are likely absent "
              "from Amazon, which would make that requirement unachievable.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
