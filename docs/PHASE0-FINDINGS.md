# Phase 0 findings — RESOLVED

Live observations against Dan's real Amazon Photos account, from a Firefox HAR
captured 2026-12-05 17:47 (246 requests, 621 unique photo/video nodes).
These **override** SPEC.md assumptions, which came from community projects of
varying vintage. Dated because this API is unversioned and undocumented.

**Verdict: the project is viable, and the Live Photo requirement is achievable.**

---

## F-1 ✅ Auth solved — the missing piece was a header, not a token

Cookies alone return 401 on every route. The live app sends **two extra headers**:

```
x-amz-clouddrive-appid: YW16bjEuYXBwbGljYXRpb24uMjllMmU2YjgxZDE3NDhjYWIxZjM4MDQwZGZmMjJkYmY
x-amzn-SessionId:       <the session-id cookie value, 19 chars>
```

The appid is base64 for:

```
amzn1.application.29e2e6b81d1748cab1f38040dff22dbf
```

This is the **Amazon Photos web application's public client id**, not a secret and
not user-specific — it identifies the calling app, the same for every customer.
`x-amzn-SessionId` simply mirrors the `session-id` cookie.

**There is no bearer token and no OAuth flow.** Cookie auth is alive and well; every
community tool's premise holds. They just omit the appid header, which is why our
probes 401'd. This is the single most important finding: `browser-cookie3` extraction
remains a valid strategy, and SPEC.md §4.1 needs only the two headers added.

Cookies the app sends (16, names only): `session-id`, `session-id-time`,
`session-token`, `at-acbuk`, `sess-at-acbuk`, `sst-acbuk`, `ubid-acbuk`, `x-acbuk`,
`lc-acbuk`, `sso-state-acbuk`, `i18n-prefs`, `csm-hit`, `cwr_s`, `cwr_u`, `ld`, `rxc`.
The `-acbuk` suffix confirms the UK region table in SPEC.md §1.1.

## F-2 ✅ Endpoints confirmed, plus a second newer API

`/drive/v1/` is correct. The real inventory call, verbatim:

```
GET https://www.amazon.co.uk/drive/v1/search
  ?asset=ALL
  &filters=type:(PHOTOS OR VIDEOS)
  &limit=200
  &lowResThumbnail=true
  &searchContext=customer
  &sort=['contentProperties.contentDate DESC']
  &groupByForTime=month
  &resourceVersion=V2&ContentType=JSON
```
→ **200**, `application/json`, ~70 KB per page.

Differences from SPEC.md §4.3's guess: no `status:(AVAILABLE)` clause, no `tempLink`,
and the extra `lowResThumbnail` / `searchContext` / `groupByForTime` params.

A **newer v2 API also exists** and is used for other features:
`/cdrs/drive/v2/account/quota`, `/cdrs/drive/v2/memories/v1/collections/this_day_filtered`.
Not needed for extraction, but worth knowing the v1 path may eventually be retired.

Thumbnails are served from `thumbnails-photos.amazon.co.uk` (163 of the 246 requests) —
irrelevant to us; we want originals only.

## F-3 ⭐ LIVE PHOTOS ARE RECOVERABLE — 90.8% of HEIC stills are paired

My first probe reported 0% and **was wrong**: it required `duration <= 4s`, but only
43 of 204 videos carry a `video` metadata object at all. Re-testing on stem match
alone:

| Measure | Count |
|---|---|
| Distinct filename stems | 462 |
| Stems with a still only | 258 |
| Stems with a video only | 45 |
| **Stems with BOTH still and video** | **159** |
| of those, HEIC + QuickTime specifically | **157** |
| **Pairing rate vs HEIC stills** | **90.8%** (157/173) |

The near-identical totals of 173 `heic` and 176 `qt` files were the giveaway.

**The requirement is achievable.** SPEC.md §7.1's pessimism was unfounded — but
§7.2's pairing algorithm must drop its duration condition, which would reject 79% of
genuine pairs.

## F-4 ⚠ Amazon renames uploads — stems are timestamps, not `IMG_nnnn`

Stored node names look like:

```
2026-12-03_10-32-13_616.heic
2026-12-03_10-32-13_616.qt
```

Not `IMG_4821.HEIC`.

> **CONFIRMED 2026-12-05.** Original iPhone filenames are genuinely lost. Verified
> from both ends: `IMG_2703` appears **nowhere** in the file's own bytes (0 occurrences
> of `IMG_2703`, `IMG_` or `2703` across 2.6 MB; no XMP packet, no
> `PreservedFileName`, no `ImageDescription`), and **nowhere** in Amazon's node
> metadata (`clientProperties`, `properties`, `sourceId` and `contentSignatures` are
> all `None`). The name only ever existed as iPhone filesystem metadata, which the
> upload does not carry.
>
> *(An intermediate note here briefly claimed Amazon did preserve the name, after Dan
> produced `IMG_2703.HEIC` files. Those came off the phone directly via Blip, not from
> Amazon, so they said nothing about what Amazon keeps. Retracted.)*

Consequences of the timestamp name:

- Pairing by stem is *more* reliable than assumed — the stem is a millisecond-precision
  capture timestamp shared by both halves.
- Filename collisions become almost impossible, so SPEC.md §9.2's suffix ladder is
  near-dead code (keep it, but it will rarely fire).
- The `.qt` extension is Amazon's label only; the bytes begin `ftypqt  `, genuine
  QuickTime. **Resolved: we write `.MOV`** so Windows and Lightroom recognise it. No
  bytes are altered. See O-2.
- 225 `jpg` files use a different, unsampled naming scheme (likely the older uploads).

## F-5 ⚠ Standalone videos cannot be attributed to a device, ever

`contentProperties.video` has **16 keys and none is `make` or `model`**:
`audioBitrate, audioChannelLayout, audioChannels, audioCodec, audioSampleRate,
bitrate, creationDate, duration, encoder, height, location, rotate, videoBitrate,
videoCodec, videoFrameRate, width`.

All 204 videos reported `model: (none)`. So:

- SPEC.md §6.3's rule 2 (`video.model` match) is **dead code — delete it**.
- Live Photo motion files are fine: 157 inherit via pair matching (rule 3).
- The remaining **45 video-only stems have no attribution path** and will land in
  `_Unsorted/`. That is now the expected outcome for standalone clips, not an edge case.

## F-6 ✅ Integrity and dates

- **`md5` present on 621/621 nodes (100%)** → MD5 verification is universal, not
  best-effort. SPEC.md §10 stands as written.
- **`image.dateTimeOriginal` on 400/417 stills (95.9%)** → the local-capture-time path
  in §8 covers almost everything; the UTC `contentDate` fallback is needed ~4% of the
  time, exactly as designed.
- `contentDate` is present on every node.

## F-7 📋 Camera models found (a SAMPLE, not a census)

| files | EXIF model | all extensions | reading |
|---|---|---|---|
| 170 | `iPhone 15 Pro` | 100% `heic` | Dan's current phone |
| 190 | `iPhone 14` | 100% `jpg` | Dawn's current phone |
| 24 | `HERO12 Black` | `jpg` | a GoPro |
| 3 | `iPhone 8` | `heic` | |
| 3 | `iPhone 7` | `jpg` | |
| 2 ea | `iPhone`, `iPhone 4`, `iPhone 5` | `jpg` | older handsets |
| 1 ea | `iPhone 6`, `E6` | `jpg` | `E6` is likely a Motorola Moto E6 |
| 223 | `(none)` | `qt`/`?`/`mp4`/`png` | 204 videos + 19 screenshots etc. |

**This is not a library census.** The HAR captured one page of the recent timeline
(554 of 621 nodes are 2026) plus the "this day in history" widget, which returns
exactly one file per year 2006–2025. True historical counts are unknown until a full
`scan` runs. But it is enough to seed config, and it validates two design decisions:

- **Model-first layout proves itself:** `HERO12 Black` gets its own folder for free.
  Under the old owner-name scheme the GoPro would have needed manual config or gone
  to `_Unsorted`.
- **Dan and Dawn's models are disjoint** (`iPhone 15 Pro` vs `iPhone 14`), as promised.

## F-8 ❌ RETRACTED — superseded by F-9

> I originally concluded: *"Dawn's phone is uploading JPEG, so her Live Photos are
> lost… likely Settings → Camera → Formats → Most Compatible."* **That was wrong, and
> the advice to change the format setting was wrong.**
>
> The reasoning failed because it generalised from a single November sample. Dawn's
> stills are indeed always JPEG — but JPEG stills carried Live Photo motion perfectly
> well for the first nine months of 2026, so the still format is not the cause.
> Retained here rather than deleted, because acting on it would have changed a camera
> setting for no reason.

## F-9 ⚠ Dawn's Live Photo motion stopped in October 2026

Measured across sampled windows (metadata only, no downloads), counting stills that
have a `LIVE_VIDEO` child asset:

| Month | iPhone 14 (Dawn) | iPhone 15 Pro (Dan) |
|---|---|---|
| 2026-01 | 12/14 — 86% | 19/21 — 90% |
| 2026-02 | 5/6 — 83% | — |
| 2026-03 | 81/83 — 98% | 42/72 — 58% |
| 2026-04 | 1/3 — 33% | 1/1 — 100% |
| 2026-05 | 183/190 — 96% | 110/160 — 69% |
| 2026-07 | 86/97 — 89% | 67/108 — 62% |
| 2026-08 | 182/182 — 100% | 61/66 — 92% |
| 2026-09 | 26/37 — 70% | 4/4 — 100% |
| **2026-10** | **0/22 — 0%** | 6/6 — 100% |
| **2026-11** | **0/18 — 0%** | 5/5 — 100% |

**A clean break between September and October 2026**, on Dawn's phone only. Dan's
phone is unaffected throughout, which rules out an Amazon-side or account-side change.

So this is specific to her device and dates from around October 2026. Candidates, in
rough order of likelihood: the **Live Photos toggle turned off in the Camera app**
(it persists once set), an iOS or Amazon Photos app update changing upload behaviour,
or a storage/low-power setting. Her stills still upload fine; only the motion halves
are absent.

Everything before October is recoverable and intact. Anything shot since is not —
the motion was never uploaded.

## F-10 ⭐ Amazon's filename timestamp is UTC, not capture-local

A real case from 29 Jan 2026:

```
Amazon node name : 2026-01-30_02-32-43_577.MOV
EXIF capture     : 2026-01-29 19:32:43  (local wall-clock)
```

Seven hours apart — Dan was in a UTC-7 timezone. **Amazon names files by UTC**, while
EXIF `dateTimeOriginal` records the wall clock where the photo was taken.

This vindicates SPEC §8's decision to file by EXIF local time and treat Amazon's
`contentDate` only as a fallback. **Filing by Amazon's filename would have put these
on the wrong day**, and the error is invisible unless you happen to test across a
timezone and a midnight.

### It also explains split Live Photo pairs in Dan's existing library

In Dan's USB-imported tree:

```
2026-01-29/IMG_0736.HEIC     <- still filed by EXIF local date (29th)
2026-01-30/IMG_0736.MOV      <- motion filed by UTC/file date (30th)
2026-01-29/IMG_0741.HEIC
2026-01-30/IMG_0741.MOV
```

The halves are in **different day folders**. The likely cause: HEIC carries EXIF
`dateTimeOriginal` (local), while a QuickTime `.MOV` carries a creation date in UTC —
so a workflow reading "date taken" from each file independently splits the pair
whenever capture happens near midnight in a non-UTC timezone.

`apltr` cannot split a pair: the motion component is a child asset and inherits its
parent still's resolved timestamp, so both halves always land in the same folder. That
is a genuine improvement over the existing workflow, not merely parity.

---

## 2026-12-05 ⭐ — verified against the PHONE, not just against Amazon

Dan pulled the same four HEIC files **straight off the iPhone with Blip** (no Amazon
involved) and compared them with the CLI's output. **All four MD5s and sizes match
exactly**, and a byte-for-byte comparison confirms identity:

| MD5 | from phone (Blip) | from Amazon (CLI) | bytes |
|---|---|---|---|
| `a1318d6fb2722c080827c0bd8948e70f` | `IMG_2703.HEIC` | `2026-11-26_16-40-56_704.heic` | 2,628,751 |
| `b066ba7c71aa9b5da986ea6ffef3e9dc` | `IMG_2704.HEIC` | `2026-11-28_19-14-05_395.heic` | 2,474,001 |
| `d199ad76ddb5b949ad4547f37a36e42a` | `IMG_2705.HEIC` | `2026-11-28_19-14-07_239.heic` | 2,146,900 |
| `228a0b33ee3328c7aae0371ab4df33c5` | `IMG_2706.HEIC` | `2026-11-28_19-14-10_644.heic` | 2,071,193 |

**This is the strongest verification available, and stronger than our own `verify`
command.** `verify` only checks downloaded bytes against the MD5 Amazon *reports* —
self-consistent, but blind to Amazon serving a re-encode and reporting a matching
hash for it. Comparing `phone → Blip → disk` against `phone → Amazon → CLI` shares no
point of failure, so matching bytes prove:

1. Amazon stores the **exact bytes the iPhone produced** — no re-encode, no metadata
   stripping, no resampling;
2. our content endpoint returns them **unaltered**;
3. the PRD's "originals, full resolution, all EXIF preserved" requirement is satisfied
   **against the source device**, not merely against Amazon's own claims.

The consecutive `IMG_2703`–`IMG_2706` run also corroborates that the date window
returned a complete set with nothing skipped.

---

## Still open

### O-1 ✅ RESOLVED — pairing is exact, via child assets
Live Photos are **one node with a child asset**, not two sibling nodes:
`childAssetTypeInfo=[{assetType:"LIVE_VIDEO"}]` on the still, and
`assets[0].assetProperties.assetType == "LIVE_VIDEO"` carrying its own id, md5 and
size. No heuristic needed. `asset=ALL` must be sent on `/search` to get the array.
`type:(VIDEOS)` never returns these. SPEC §7.2's stem/timestamp/duration algorithm
has been deleted.

### O-2 ✅ RESOLVED — yes, rename `qt` → `.MOV`
Confirmed on disk: the downloaded bytes begin `....ftypqt  `, a genuine QuickTime
brand. `.qt` is only Amazon's label. We write `.MOV` so Windows and Lightroom
recognise it; no bytes are altered. The asset's API `name` duplicates its parent's
`.heic` name, so the stem comes from the parent.

### O-3 ✅ RESOLVED — library census
- **102,541** photos + videos (`type:(PHOTOS OR VIDEOS)`)
- **3,666** videos totalling **227 GB** (from `account/usage`)
- 2026 alone: 4,698 files; Nov 2026: 737
- Destination drive `D:` has 443 GB free — enough, but a full pull is mostly video
  bytes and worth planning in date slices.

### O-5 ✅ CLOSED — the original filename is lost, and that is accepted
Not in the file (no XMP, no `PreservedFileName`, no `ImageDescription`, no occurrence
of the string anywhere in 2.6 MB of bytes) and not in Amazon's metadata (all of
`clientProperties`, `properties`, `sourceId`, `contentSignatures` are `None`). It was
only ever iPhone filesystem metadata.

The timestamp name is what we use, and it is arguably the better choice: globally
unique, millisecond-precise, chronologically sortable, and it shares a stem between a
Live Photo's still and its motion component. Dan's verdict: "no big issue".

### O-4 ✅ RESOLVED — the content endpoint serves byte-exact originals
`GET https://content-eu.drive.amazonaws.com/nodes/{id}/content?download=true&ownerId=…`
returned `image/heic`, `content-length: 2097093`, with byte count **and MD5 exactly
matching** the node metadata. A 15-file end-to-end run verified 15/15, zero mismatches.
Works for `ASSET` ids too.

---

## 2026-12-05 — end-to-end test run (26–28 Nov 2026)

Working CLI built and run against the live account:

```
15 files, 44.7 MiB -> D:\Photos\AmazonImport
15 downloaded, 0 already present, 0 failed
15 verified, 0 missing, 0 corrupt
re-run: "Nothing to do -- all 15 files already downloaded."
```

Resulting tree:

```
iPhone15Pro/2026/2026-11-26/2026-11-26_16-40-56_704.heic
iPhone15Pro/2026/2026-11-26/2026-11-26_16-40-56_704.MOV
iPhone15Pro/2026/2026-11-28/2026-11-28_19-14-05_395.heic + .MOV
iPhone15Pro/2026/2026-11-28/2026-11-28_19-14-07_239.heic + .MOV
iPhone15Pro/2026/2026-11-28/2026-11-28_19-14-10_644.heic + .MOV
iPhone14/2026/2026-11-26/  3 x .jpeg
iPhone14/2026/2026-11-27/  2 x .jpeg
iPhone14/2026/2026-11-28/  2 x .jpeg
```

Confirmed: 4 Live Photo pairs (all Dan's iPhone 15 Pro, none from Dawn's iPhone 14 —
consistent with F-8), file magic `ftypheic` / `ftypqt  `, EXIF `Apple` +
`iPhone 15 Pro` / `iPhone 14` strings intact, JPEG SOI/EOI intact, mtimes set to
capture time, nothing in `_Unsorted/`.

---

## Method notes

- Claude in Chrome cannot drive `amazon.co.uk` (blocked as a payment domain), so all
  probing was manual: DevTools console scripts, then a Firefox HAR.
- `tools/sanitize_har.py` and `tools/analyse_nodes.py` process the HAR **locally** and
  emit aggregates only. Header values matching
  `authoriz|token|cookie|session|csrf|secret|key|customerId|ownerId|accountId|deviceId`
  are redacted; no GPS, no account ids, no file listings.
- The first sanitizer pass **did leak `customerId` into the report** before the regex
  was tightened. Fixed. The raw HAR still contains full session cookies and should be
  **deleted** — it is credential material:
  `C:\Users\Dan\Desktop\www.amazon.co.uk_Archive [26-12-05 17-47-13].har`


---

## 2026-12-05 ⭐⭐ — full-day comparison against Dan's existing Lightroom library

The strongest test so far: download **30 Jan 2026** from Amazon and compare against
`D:\Photos\Dans Photos\photos\2026\2026-01-30`, a folder populated years ago over
USB. Both sides read-only; nothing in Amazon or in that tree was modified.

```
reference folder : 18 files, 18 distinct hashes
amazon download  : 24 files, 24 distinct hashes
MATCHED (byte-identical): 16
```

**All 16 of Dan's files matched byte-for-byte** — 8 HEIC stills and all 8 Live Photo
motion components:

| USB import | Amazon via apltr | bytes |
|---|---|---|
| `IMG_0742.HEIC` / `.MOV` | `2026-01-30_11-54-22_134.heic` / `.MOV` | 2,188,985 / 2,474,963 |
| `IMG_0743.HEIC` / `.MOV` | `2026-01-30_13-13-16_674.heic` / `.MOV` | 2,323,017 / 3,924,224 |
| `IMG_0744.HEIC` / `.MOV` | `2026-01-30_14-28-02_451.heic` / `.MOV` | 2,307,544 / 4,263,898 |
| `IMG_0745.HEIC` / `.MOV` | `2026-01-30_19-03-07_522.heic` / `.MOV` | 1,668,504 / 2,120,644 |
| `IMG_0746.HEIC` / `.MOV` | `2026-01-30_20-25-55_198.heic` / `.MOV` | 1,815,945 / 2,872,365 |
| `IMG_0748.HEIC` / `.MOV` | `2026-01-30_21-10-40_779.heic` / `.MOV` | 1,596,710 / 3,746,880 |
| `IMG_0749.HEIC` / `.MOV` | `2026-01-30_21-13-13_853.heic` / `.MOV` | 1,588,975 / 3,101,445 |
| `IMG_0750.HEIC` / `.MOV` | `2026-01-30_21-18-20_929.heic` / `.MOV` | 1,450,756 / 3,235,109 |

**Every difference is explained, and none is a defect:**

- **2 files in the reference but not in our 30 Jan**: `IMG_0736.MOV`, `IMG_0741.MOV`.
  Both *are* in Amazon, as `LIVE_VIDEO` assets captured **29 Jan** at 19:32 and 21:38
  local. They were misfiled into the 30th by the old USB workflow while their stills
  went to the 29th — see F-10. `apltr` files both halves on the 29th, together.
- **8 files in our 30 Jan but not in the reference**: 4 JPEG + 3 Live Photo MOVs from
  **Dawn's iPhone 14**, plus one PNG screenshot. The reference is "Dans Photos", so
  Dawn's files were never in it. The device-based tree separated them automatically —
  and these 3 motion files are what disproved F-8.
- The PNG screenshot went to `_Unsorted/` with reason `no_exif_model`, as designed.

**Nothing in Amazon for that date is missing from the download, and nothing in the
reference folder is missing from Amazon.**


---

## 2026-12-05 — F-11 ⚠ `contentDate` has two different meanings, and GPS fixes the rest

Prompted by Dan asking whether GPS could supply the correct UTC offset. It can — but
investigating it uncovered something more important.

### GPS availability
Of 2,055 sampled nodes: **1,085 carry `location`** (ISO 6709, e.g.
`+40.306222-111.736625`), 1,044 carry `gpsTimeStamp`, 714 `gpsDateStamp`.

### Most files never needed it
`dateTimeOriginal` is already local wall-clock, so stills need no lookup at all:

| capture source | share |
|---|---|
| `dateTimeOriginal` (direct or inherited by a Live Photo asset) | ~98% |
| UTC fallback | ~2% |

**14 files** in the sample have a local capture date differing from Amazon's UTC
`contentDate` date — exactly the files the EXIF-first rule gets right and a UTC-based
rule would misfile.

### Dan travels, so this is not theoretical
Offsets derived from `dateTimeOriginal − gpsTimeStamp` across 917 nodes: UTC+1 (314),
UTC+3 (259), UTC+0 (157), UTC+8 (149), UTC−4 (14), UTC−7 (11), plus UTC+2, +3:30, −6.

### ⚠ The real discovery: `contentDate` is UTC for photos, LOCAL for videos

| Node kind | `contentDate` | true UTC value |
|---|---|---|
| photo | genuine **UTC** | `contentDate` |
| video | **local wall-clock** | `video.creationDate` |

Evidence — `contentDate − video.creationDate` equals the local offset exactly:

```
2026-05-01_21-46-15.mov  contentDate 21:46:15Z  creationDate 18:46:15Z  +3h  Riga (UTC+3)
2026-05-03_12-39-13.mov  contentDate 12:39:13Z  creationDate 09:39:13Z  +3h  Riga
2026-05-03_21-54-22.mov  contentDate 21:54:22Z  creationDate 18:54:22Z  +3h  Riga
2026-05-05_08-51-44.mov  contentDate 08:51:44Z  creationDate 07:51:44Z  +1h  London (BST)
```

Whereas for photos `contentDate` equals the UTC filename on 490 of 507 nodes, and the
Utah HEIC's `contentDate` sat 7h from its local `dateTimeOriginal`.

**This caused a real bug, briefly.** Applying the GPS conversion uniformly moved a Utah
clip from 20:12 to 13:12 — a 7-hour error in the wrong direction, on a file that had
been correct beforehand. Caught because the shift looked too large to be a real
offset. Videos now take `contentDate` as-is.

Also worth noting: Amazon's **filename** is unreliable as a time source. For photos it
is UTC; for videos it is sometimes UTC, sometimes local, sometimes `creationDate+1h`.
It is used only as a filename.

### Implemented
- `apltr/util/geo.py` — ISO 6709 parsing, `timezonefinder` lookup, graceful degradation
- `resolve_capture_local()` — media-kind-aware, six-step order (SPEC §8)
- Source tags gain `+gps` when GPS chose the zone, so every such file is auditable
- 13 new tests, including the Utah and Riga cases as regression fixtures

### Net effect
Nearly all files were already filed correctly, because `dateTimeOriginal` is local.
The changes matter for the ~2% on a UTC fallback — overwhelmingly **standalone videos**,
of which 41 of 50 in the wider sample carry GPS.

---

## 2026-12-06 — F-12 ✅ the downloaded files carry MORE than Amazon's API admits

Prompted by Dan asking whether Lightroom would misfile `.MOV` files on the midnight
boundary. Read the QuickTime atoms of downloaded files directly (no modification).

### Every `.MOV` carries a local time WITH its UTC offset

```
com.apple.quicktime.creationdate = 2026-01-29T19:32:43-0700
moov/mvhd creation_time          = 2026-01-30 02:32:43 UTC
com.apple.quicktime.ISO6709      = +40.3062-111.7366
```

Both representations are present and consistent. **This independently confirms the
F-11 conclusions from Apple's own metadata** — the clip was shot at 19:32 local on
the 29th, exactly where `apltr` files it, derived separately from Amazon's
`contentDate`/`creationDate` delta.

Consequence for import: a reader that takes `mvhd` and treats it as local time moves
the file to the next day. Hence **`Add`, never Copy-with-date-organise** (SPEC §16).

### ⭐ Standalone videos CAN be attributed — F-5 was about the API, not the files

F-5 established that Amazon's API returns no `make`/`model` for video nodes, which is
why standalone clips go to `_Unsorted`. But the files themselves do carry it:

| downloaded file | `make` | model strings found |
|---|---|---|
| `_Unsorted/…/03-12-28_000.mov` | `Apple` | `iPhone 15 Pro`, `iPhone 15 Pro back ca…` |
| `iPhone14/…/09-24-55_040.MOV` | `Apple` | `iPhone 14`, `iPhone 14 back camera` |

So `_Unsorted` is a limitation of **Amazon's metadata**, not of the media. Filing
clips correctly is possible by reading `com.apple.quicktime.model` after download.

**Implemented 2026-12-11** (SPEC §6.3 rule 3) as a staging step: download →
verify → read model → place. Checked against Dan's existing library: 600/600
`.MOV` files from 2026 read `iPhone 15 Pro`; clips with no model atom (edited
exports, WhatsApp MP4s) correctly read as none and stay in `_Unsorted`.

### Also confirmed
Amazon's **filename** is unreliable as a time source and is used only as a name: for
photos it is UTC, for videos sometimes UTC, sometimes local, sometimes
`creationDate + 1h`. The authoritative values are the ones in SPEC §8.
