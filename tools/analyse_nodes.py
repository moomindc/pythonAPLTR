#!/usr/bin/env python3
"""
Deep node analysis of a HAR, re-testing Live Photo pairing WITHOUT relying on
video duration (which is mostly absent). Aggregates only; no credentials, no
GPS, no account ids, no full file listings.

    python -I tools/analyse_nodes.py "C:/path/to/file.har"
"""
import json, sys, re, collections
from pathlib import Path

def harvest(obj, acc=None):
    if acc is None: acc = []
    if isinstance(obj, dict):
        if isinstance(obj.get("contentProperties"), dict): acc.append(obj)
        for v in obj.values(): harvest(v, acc)
    elif isinstance(obj, list):
        for v in obj: harvest(v, acc)
    return acc

def main(p):
    try: sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
    har = json.loads(Path(p).read_text(encoding="utf-8", errors="replace"))
    nodes = []
    for e in har.get("log", {}).get("entries", []):
        c = (e.get("response", {}).get("content") or {})
        if "json" in (c.get("mimeType") or "") and c.get("text"):
            try: nodes.extend(harvest(json.loads(c["text"])))
            except Exception: pass
    nodes = list({n.get("id") or i: n for i, n in enumerate(nodes)}.values())
    print(f"# Node analysis\n\nUnique nodes: **{len(nodes)}**\n")

    # ---- union of schema keys across ALL nodes (not just the first) --------
    ku = {"node": set(), "contentProperties": set(), "image": set(), "video": set()}
    has_video_obj = has_image_obj = 0
    for n in nodes:
        ku["node"] |= set(n.keys())
        cp = n.get("contentProperties") or {}
        ku["contentProperties"] |= set(cp.keys())
        if isinstance(cp.get("image"), dict): ku["image"] |= set(cp["image"].keys()); has_image_obj += 1
        if isinstance(cp.get("video"), dict): ku["video"] |= set(cp["video"].keys()); has_video_obj += 1
    print("## Schema (union across all nodes)\n")
    for k, v in ku.items():
        print(f"- **{k}** ({len(v)}): `{','.join(sorted(v)) or '(never present)'}`")
    print(f"\n- nodes with `contentProperties.image`: {has_image_obj}")
    print(f"- nodes with `contentProperties.video`: {has_video_obj}  "
          f"<- if 0, videos carry NO technical metadata at all")

    # ---- classify -------------------------------------------------------
    stems = collections.defaultdict(lambda: {"img": [], "vid": []})
    ext_by_kind = collections.defaultdict(collections.Counter)
    durations, vid_models, vid_no_meta = [], collections.Counter(), 0
    years = collections.Counter()
    model_ext = collections.defaultdict(collections.Counter)

    for n in nodes:
        cp = n.get("contentProperties") or {}
        ct = cp.get("contentType") or ""
        ext = (cp.get("extension") or "?").lower()
        name = n.get("name") or ""
        stem = re.sub(r"\.[^.]+$", "", name).upper()
        img = cp.get("image") if isinstance(cp.get("image"), dict) else {}
        vid = cp.get("video") if isinstance(cp.get("video"), dict) else {}
        model = (img.get("model") or vid.get("model") or "(none)").strip()
        cd = cp.get("contentDate") or ""
        if cd[:4].isdigit(): years[cd[:4]] += 1
        kind = "image" if ct.startswith("image/") else "video" if ct.startswith("video/") else "other"
        ext_by_kind[kind][ext] += 1
        model_ext[model][ext] += 1
        if kind == "image" and stem: stems[stem]["img"].append(ext)
        if kind == "video":
            if stem: stems[stem]["vid"].append(ext)
            if vid.get("duration") is not None: durations.append(vid["duration"])
            vid_models[model] += 1
            if not vid: vid_no_meta += 1

    print("\n## Extensions by media kind\n")
    for k, c in ext_by_kind.items():
        print(f"- **{k}**: {dict(c.most_common())}")

    # ---- THE RE-TEST: stem pairing, duration ignored --------------------
    both = {s: v for s, v in stems.items() if v["img"] and v["vid"]}
    heic_qt = {s: v for s, v in both.items()
               if any(e in ("heic", "heif") for e in v["img"])
               and any(e in ("qt", "mov") for e in v["vid"])}
    img_only = sum(1 for v in stems.values() if v["img"] and not v["vid"])
    vid_only = sum(1 for v in stems.values() if v["vid"] and not v["img"])
    n_img = sum(1 for v in stems.values() if v["img"])

    print("\n## LIVE PHOTO PAIRING - re-tested, duration ignored\n")
    print(f"- distinct stems: {len(stems)}")
    print(f"- stems with still only: {img_only}")
    print(f"- stems with video only: {vid_only}")
    print(f"- **stems with BOTH still and video: {len(both)}**")
    print(f"- of those, HEIC + QT/MOV specifically: **{len(heic_qt)}**")
    print(f"- pairing rate vs stems-with-a-still: **{100*len(both)/n_img:.1f}%**" if n_img else "")
    heic_stems = sum(1 for v in stems.values() if any(e in ("heic","heif") for e in v["img"]))
    if heic_stems:
        print(f"- pairing rate vs HEIC stills specifically: "
              f"**{100*len(heic_qt)/heic_stems:.1f}%**  ({len(heic_qt)}/{heic_stems})")
    if both:
        print("\n  example stems (extensions only, no full paths):")
        for s, v in list(both.items())[:8]:
            print(f"    {s}: img={v['img']} + vid={v['vid']}")

    print("\n## Video metadata availability\n")
    print(f"- videos with NO `contentProperties.video` object: {vid_no_meta}")
    print(f"- videos with a duration value: {len(durations)}")
    if durations:
        ds = sorted(durations)
        print(f"- duration min/median/max: {ds[0]:.2f} / {ds[len(ds)//2]:.2f} / {ds[-1]:.2f} s")
        print(f"- durations <= 4s: {sum(1 for d in ds if d <= 4)}")
    print(f"- video 'model' values: {dict(vid_models.most_common(8))}")

    print("\n## Model x extension crosstab\n")
    print("| model | extensions |\n|---|---|")
    for m, c in sorted(model_ext.items(), key=lambda kv: -sum(kv[1].values())):
        print(f"| `{m}` | {dict(c.most_common())} |")

    print("\n## Files per year (contentDate)\n")
    for y, c in sorted(years.items()):
        print(f"- {y}: {c}")

if __name__ == "__main__":
    if len(sys.argv) != 2: print(__doc__); sys.exit(2)
    main(sys.argv[1])
