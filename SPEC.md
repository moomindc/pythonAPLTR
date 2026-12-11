# Technical Specification — `apltr`

**Amazon Photos → Lightroom Classic original-media extractor**
Companion to `PRD.md`. Status: v0.3.0 · written 2026-12-05 · reviewed 2026-12-11

---

## 0. Read this first — implementation status (v0.3.0, 2026-12-11)

This document began as a design written *before* Phase 0, and Phase 0 overturned a
lot of it. Sections are corrected in place where the change matters; this table is
the authoritative list of where the code and the original design part ways. **When
this spec and the code disagree, the code (and its tests) are right.**

| Area | Spec said | Code does |
|---|---|---|
| Auth (§4.1, §15) | `auth login`, `browser-cookie3`, keyring | Reads Firefox's `cookies.sqlite` (and its `-wal`) fresh on every run. Nothing stored, no `auth` command |
| Cookie destinations | — | Cookies only sent over HTTPS to Amazon-owned hosts; discovered content host is allow-listed (`api/client.py: trusted_url`) |
| Scan completeness (§4.3) | — | **Added.** `/search` paging is checked against Amazon's `count`; short or shifting enumerations raise and the window is not credited |
| Re-scan policy (§11) | "`sync` runs `scan` implicitly if the cache does not cover the range" | **Changed.** `sync` re-scans its whole window every run (late uploads). `--no-rescan` restores cache-trusting behaviour |
| Deleted nodes | — | **Added.** A complete scan flags cached nodes it no longer sees (`node.gone_utc`); they are not downloaded |
| Schema (§5) | as listed | See `index/store.py` (schema v3). `scan_cursor` not built; `capture_source`, `asset_type`, `parent_node_id`, `gone_utc` added |
| Config (§12) | env-var overrides, `logging:`, `exclude_motion_from_import` | No env vars, no log file. Keys are exactly those in `config.py`, unknown keys rejected. Motion layout is `lightroom.motion_subfolder` |
| Logging (§13) | rotating log file, `models.csv`, `--json` | Not built. Console output + per-run CSV manifest + `_Unsorted/_why.csv` |
| Downloads (§10) | MD5 mismatch retried once in-run | Recorded as failed; not "settled", so the next run retries it. Ctrl+C finishes in-flight files and exits 130 |
| Path safety (§9.3) | FAT32 rejection; `\\?\` on all long paths | FAT32 check not built. Long-path prefix only on directory creation. Names sanitised against traversal and device names |
| Commands (§11) | `auth`, `probe`, `report`, `--owner`, `--type`, `--json` … | Built: `doctor`, `scan`, `plan`, `sync`, `verify`, `gaps`. See §11 |
| Modules (§3) | `download/planner.py`, `report/render.py` | Do not exist; planning and rendering live in `cli.py`. Added `util/qtmeta.py` |
| Video filing (§6.3) | standalone clips → `_Unsorted` | **Added.** Filed by the model inside the downloaded file (reason `file_model`); see §6.3 rule 3 |

---

## 1. Context and constraints

Amazon publishes **no public Photos API**. The only route to original files is the
undocumented internal Drive v1 REST API that the Amazon Photos web app itself uses,
authenticated with the browser's Amazon session cookies. Every community tool in this
space (Python `amazon-photos`, the Go `aphotos` CLI, `amz-photos`, `rainbarrel`) works
this way; there is no alternative that yields originals.

Three consequences drive the whole design:

1. **The API contract is unstable.** All endpoint and schema knowledge is quarantined in
   a single module so a breakage is one file to fix, and it is detected by a `doctor`
   command rather than by a corrupted download.
2. **Auth is cookie-based and expires.** The tool must treat 401 as a normal, expected
   event and remain perfectly resumable across it. *(Verified: cookies alone are not
   enough — two headers are also required. See §4.1.)*
3. **We must be a polite client.** Bounded concurrency, honest backoff, read-only.

### 1.1 Regional note (important for this account)

Dan's account is UK (`amazon.co.uk`). Cookie names and content hostnames are **region
specific** — US accounts use `ubid-main` / `at-main`, UK accounts use `ubid-acbuk` /
`at-acbuk`, and content is served from the EU host rather than NA. Hardcoding US values
is the single most common reason these tools "don't work in the UK". The client therefore:

- resolves cookie names from a region table keyed on configured `region` (default `uk`);
- **discovers** `metadataUrl` and `contentUrl` at runtime from
  `GET /drive/v1/account/endpoint` rather than hardcoding either.

---

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Language | Python ≥3.12 (dev machine: 3.14.5) | As specified |
| CLI framework | **Typer** | Type-hint-driven commands, subcommands, free `--help`; less boilerplate than argparse/click |
| HTTP | **httpx** (sync client + thread pool, or async) | HTTP/2, connection pooling, timeouts, cookie jar, testable via `respx` |
| Retries/backoff | **tenacity** | Declarative retry policy with jitter |
| Config | **pydantic-settings** + YAML | Validated config with clear errors; env-var override |
| State | **sqlite3** (stdlib) | Zero-dep, single-file, transactional ledger. No ORM needed |
| Progress/output | **rich** | Progress bars, tables, readable logs |
| Cookie capture | **browser-cookie3** (optional) + manual paste | Reads Chrome/Edge cookies on Windows via DPAPI; manual paste always available as fallback |
| Secret storage | **keyring** | Windows Credential Manager; no plaintext secrets on disk |
| Paths/dirs | **platformdirs** | Correct per-user config/cache/log locations |
| Testing | **pytest**, **respx**, **pytest-cov** | Network-free unit tests against recorded fixtures |
| Packaging | **uv** + `pyproject.toml` | Fast, reproducible; `uv run apltr …` |
| Lint/format | **ruff**, **mypy** | Cheap correctness |

**Deliberately not used:** `exiftool` / `pyexiv2` / `pillow-heif` for writing. Nothing
in the pipeline writes to media files. A read-only `pillow-heif`/`exifread` dependency is
permitted *only* inside `verify --deep` as an optional sanity check, and is not required
for normal operation.

---

## 3. Architecture

```
apltr/
  __main__.py            entry point
  cli.py                 Typer app: command definitions, argument parsing only
  config.py              pydantic-settings models, YAML loading, validation
  auth/
    cookies.py           region cookie table, browser extraction, keyring storage
    session.py           authenticated httpx client factory, 401 detection
  api/
    client.py            ★ THE ONLY MODULE THAT KNOWS AMAZON'S API ★
    models.py            pydantic models for Node / ContentProperties / Image / Video
    filters.py           filter-DSL builder (date ranges, type, status)
  index/
    scanner.py           paginated enumeration -> node cache
    store.py             SQLite schema, upserts, queries
  filing/
    device.py            model -> folder name; optional model -> owner map; reason codes
    livephoto.py         still/motion pairing algorithm
  download/
    planner.py           node cache + date range -> ordered work list
    fetcher.py           concurrent, rate-limited, MD5-verified downloads
    layout.py            destination path construction, collision policy
  report/
    manifest.py          CSV/JSONL run manifests
    render.py            rich tables for plan/report output
  util/
    paths.py             Windows long-path handling, safe filenames, sync-folder guard
    timestamps.py        UTC <-> local capture-date resolution
    hashing.py           streaming MD5
```

**Dependency rule:** `cli` → `download`/`index`/`report` → `filing` → `api` → `auth`.
Nothing below `api` imports anything above it. `api/client.py` is the only file that
contains a URL.

---

## 4. The Amazon API layer

> Everything in this section is **reverse-engineered and unversioned**. Treat the exact
> strings as a starting hypothesis to be confirmed against the live account in Phase 0,
> not as documented fact. The structure of the code must survive any of these details
> changing.

### 4.1 Authentication

> **VERIFIED 2026-12-05** against the live account — see `docs/PHASE0-FINDINGS.md` F-1.
> Cookies alone return **401 on every route**. Two headers are also required. This is
> why every naive cookie-only attempt fails, and it is not documented anywhere.

**Required headers** (the missing piece):

| Header | Value | Notes |
|---|---|---|
| `x-amz-clouddrive-appid` | `YW16bjEuYXBwbGljYXRpb24uMjllMmU2YjgxZDE3NDhjYWIxZjM4MDQwZGZmMjJkYmY` | base64 of `amzn1.application.29e2e6b81d1748cab1f38040dff22dbf` — the Photos web app's **public client id**, identical for every customer. Not a secret, not user-specific. Hardcode it; treat a change as API breakage |
| `x-amzn-SessionId` | the `session-id` cookie value | Mirrors the cookie, sent as a header too |
| `User-Agent` | a current desktop browser string | Functional requirement of the endpoint |
| `Accept` | `application/json, text/javascript, */*; q=0.01` | |
| `Referer` | `https://www.amazon.co.uk/` | Sent by the app on every call |
| `X-Requested-With` | `XMLHttpRequest` | Sent on some routes; harmless everywhere |

**Required cookies** (UK account). The live app sends 16; these are the ones that
carry authentication:

| Cookie | Purpose |
|---|---|
| `session-id` | Session identifier (also sent as `x-amzn-SessionId`) |
| `session-token` | Session authentication material |
| `at-acbuk` | Access token (US: `at-main`) |
| `sess-at-acbuk` | Session-scoped access token |
| `sst-acbuk` | Secure session token |
| `ubid-acbuk` | Device/browser id (US: `ubid-main`) |
| `x-acbuk` | Persistent identity token |

The `-acbuk` suffix confirms the UK region table in §1.1. Safest approach is to send
**every** `amazon.co.uk` cookie rather than a curated subset — the auth set is
undocumented and may change. Non-auth cookies (`csm-hit`, `cwr_*`, `ld`, `rxc`,
`i18n-prefs`, `lc-acbuk`, `sso-state-acbuk`) are harmless to include.

**There is no bearer token and no OAuth flow.** `browser-cookie3` extraction remains a
valid strategy.

> **As built (supersedes the original plan below):** cookies are read from Firefox's
> `cookies.sqlite` on every run (`auth/cookies.py`). Chrome 127+ App-Bound Encryption
> makes Chromium browsers unreadable. Nothing is stored; there is no `auth` command.
> The database is copied **with its `-wal` file** — a fresh login may exist only
> there. Only cookies whose host is exactly the region domain or a subdomain of it
> are read.

*Original plan, not built:* `apltr auth login --browser edge` via `browser-cookie3`,
or `--paste`; stored in `keyring`; `apltr auth status`.

Every request also sends a realistic `User-Agent` matching a current desktop browser —
this is a functional requirement of the endpoint, not an attempt at concealment.

### 4.2 Endpoint discovery

```
GET {base}/drive/v1/account/endpoint
→ { "customerExists": true,
    "metadataUrl":  "https://www.amazon.co.uk/drive/v1/",
    "contentUrl":   "https://content-eu.drive.amazonaws.com/cdproxy/" }
```

Both URLs are cached in config state and refreshed when `doctor` runs. All later calls
are built from them.

### 4.3 Node enumeration

> **VERIFIED 2026-12-05.** The live app's actual inventory call, copied verbatim from
> the HAR (returns 200, `application/json`, ~70 KB/page):
>
> ```
> GET https://www.amazon.co.uk/drive/v1/search
>   ?asset=ALL
>   &filters=type:(PHOTOS OR VIDEOS)
>   &limit=200
>   &lowResThumbnail=true
>   &searchContext=customer
>   &sort=['contentProperties.contentDate DESC']
>   &groupByForTime=month
>   &resourceVersion=V2&ContentType=JSON
> ```
>
> Note it sends **no** `status:(AVAILABLE)` clause and **no** `tempLink`. We add the
> status filter deliberately (to exclude trashed nodes) and sort ASC rather than DESC
> for stable pagination. `lowResThumbnail` and `groupByForTime` are UI concerns we omit.

Our call, modelled on the above:

```
GET {metadataUrl}search
  ?filters=<filter-dsl>
  &limit=200
  &sort=['contentProperties.contentDate ASC']
  &offset=0            (or &startToken=<nextToken> for cursor paging)
  &asset=ALL
  &searchContext=customer
  &resourceVersion=V2
  &ContentType=JSON
  &_=<epoch-ms>        (cache-buster the app always sends)
```

Response: `{ "count": n, "nextToken": "...", "data": [ Node, … ] }`

**Filter grammar — VERIFIED 2026-12-05.** The two endpoints accept *different*
field sets, and mixing them up produces 400s and one 500:

| Filter field | `/drive/v1/search` | `/drive/v1/nodes` |
|---|---|---|
| `type:(PHOTOS OR VIDEOS)` | ✅ | ❌ `Invalid filter` |
| `status:(AVAILABLE)` | ✅ | ✅ |
| `kind:(FILE)` | ❌ `Invalid fieldName` | ✅ |
| `contentDate:[a TO b]` | ✅ **use this** | ❌ `Invalid filter` |
| `contentProperties.contentDate:[a TO b]` | 💥 **HTTP 500** | ✅ |
| `timeYear` / `timeMonth` / `timeDay` | ✅ | ❌ |
| `createdDate` / `modifiedDate` `[a TO b]` | ✅ | ✅ |

We use `/search` with `type` + `status` + `contentDate`. Note `contentDate` there,
**not** `contentProperties.contentDate` — that spelling belongs to `/nodes` and
returns a 500 on `/search`.

**Completeness check (added 2026-12-11).** Every `/search` page carries `count`, the
total matches for the filter. `AmazonPhotos.search()` de-duplicates by node id and
raises `ApiBreakage` if (a) paging ends with fewer distinct nodes than `count`, (b)
`count` changes between pages (an upload or deletion shifted the offsets), or (c)
more than 500,000 nodes arrive. The scan run is then recorded as failed, so the
window is **not** credited as scanned and nothing is downloaded from the partial
list. If Amazon ever stops sending `count`, the check silently degrades to the old
behaviour (trust the paging) — `count` was present in every Phase 0 response.

**Filter DSL** (`api/filters.py` builds these; max **8** filter parameters per request):

```
kind:(FILE)
status:(AVAILABLE)
type:(PHOTOS OR VIDEOS)
contentProperties.contentDate:(2026-01-01T00:00:00.000Z TO 2026-04-01T00:00:00.000Z)
```

- `contentProperties.contentDate` supports range and equality queries — this is the
  **server-side** date filter and the backbone of `--from`/`--to`.
- `status:(AVAILABLE)` is mandatory; it excludes `TRASH` and `PENDING` nodes. Trashed
  content must never be downloaded.
- Sort ascending by `contentDate` for stable, resumable pagination (the API's own default
  is `DESC`, which is unstable while new uploads arrive).

### 4.4 Node model

> **VERIFIED 2026-12-05** — field names below are the observed union across 621 real
> nodes, not guesses. Full key lists in `docs/PHASE0-FINDINGS.md` F-5.

```python
class ImageProps(BaseModel):
    make: str | None             # "Apple"
    model: str | None            # "iPhone 15 Pro"   <-- THE filing key
    dateTimeOriginal: str | None # local wall-clock capture time (95.9% present)
    dateTimeDigitized: str | None
    contentIdentifier: str | None # Apple Live Photo UUID -- see §7.2 note
    width: int | None
    height: int | None
    # also: apertureValue colorSpace dateTime exposureMode exposureProgram
    # exposureTime flash focalLength gpsDateStamp gpsTimeStamp location
    # meteringMode orientation resolutionUnit sensingMethod sharpness software
    # subSecTime subSecTimeDigitized subSecTimeOriginal whiteBalance

class VideoProps(BaseModel):
    # !! NO make/model FIELD EXISTS. All 204 sampled videos had no device info.
    # Standalone videos therefore CANNOT be attributed -- see 6.3 and F-5.
    duration: float | None       # present on only 43/204 -- DO NOT rely on it
    creationDate: str | None
    width: int | None
    height: int | None
    videoCodec: str | None
    videoFrameRate: float | None
    rotate: int | None
    # also: audioBitrate audioChannelLayout audioChannels audioCodec
    # audioSampleRate bitrate encoder location videoBitrate

class ContentProperties(BaseModel):
    size: int
    md5: str                     # <-- 100% populated (621/621). Verification is universal
    contentType: str             # "image/heic", "video/quicktime"
    extension: str
    contentDate: datetime        # UTC
    version: int | None
    image: ImageProps | None
    video: VideoProps | None

class Node(BaseModel):
    id: str
    name: str                    # e.g. "2026-12-03_10-32-13_616.heic" -- see 9.1
    kind: Literal["FILE", "FOLDER", "ASSET"]
    status: str
    createdDate: datetime
    modifiedDate: datetime
    ownerId: str | None
    contentProperties: ContentProperties | None
    # also observed, unexplored, possibly useful for exact Live Photo pairing:
    # assets, assetProperties, childAssetTypeInfo, subKinds, properties,
    # clientProperties, sourceId, transforms, labels, keywords
```

Unknown fields are tolerated (`model_config = ConfigDict(extra="allow")`) so an Amazon
schema addition never breaks a run. A *missing* critical field (`id`, `md5`, `size`)
fails that node loudly and records a reason code.

### 4.5 Content download

```
GET {contentUrl}nodes/{node_id}/content?download=true&ownerId={owner_id}
```

- Streamed in chunks (1 MiB), MD5 computed on the fly.
- `Accept-Encoding: identity` — no transport re-encoding of binary payloads.
- Response `Content-Length` cross-checked against `contentProperties.size`.
- **Never** request a preview/thumbnail/`viewBox` variant. Any response whose length or
  MD5 disagrees with the node metadata is discarded as a suspected derivative.

> **VERIFIED 2026-12-05 — originals confirmed.** `contentUrl` resolves to
> `https://content-eu.drive.amazonaws.com`, and
> `GET {contentUrl}/nodes/{id}/content?download=true&ownerId=…` returned
> `image/heic`, `content-length: 2097093`, byte count and MD5 both exactly matching
> the node metadata. The same endpoint serves **ASSET** ids, which is how Live Photo
> motion components are fetched. A 15-file end-to-end run verified 15/15 with zero
> mismatches.

---

## 5. Data model (local SQLite)

Single file: `<config_dir>/apltr/state.db`. WAL mode.

```sql
-- ORIGINAL DESIGN. The live schema is in index/store.py (user_version 3): it adds
-- capture_source, parent_node_id, asset_type, content_identifier, owner_id and
-- gone_utc, drops pair_node_id/pair_role, and has no scan_cursor table.
CREATE TABLE node (                 -- cached Amazon metadata
  node_id            TEXT PRIMARY KEY,
  name               TEXT NOT NULL,
  content_type       TEXT,
  extension          TEXT,
  size               INTEGER NOT NULL,
  md5                TEXT NOT NULL,
  content_date_utc   TEXT NOT NULL,  -- ISO8601 UTC
  capture_local      TEXT,           -- resolved local wall-clock (see §8)
  camera_make        TEXT,
  camera_model       TEXT,
  media_kind         TEXT NOT NULL,  -- photo | video
  video_duration     REAL,
  model_folder       TEXT,           -- "iPhone15ProMax" | NULL (-> _Unsorted)
  owner              TEXT,           -- Daniel | Dawn | NULL -- REPORTING ONLY
  filing_reason      TEXT NOT NULL,  -- see §6.3 reason codes
  pair_node_id       TEXT,           -- Live Photo counterpart
  pair_role          TEXT,           -- still | motion | NULL
  raw_json           TEXT NOT NULL,  -- full node, for forensics/replay
  first_seen_utc     TEXT NOT NULL,
  last_seen_utc      TEXT NOT NULL
);
CREATE INDEX idx_node_date  ON node(content_date_utc);
CREATE INDEX idx_node_md5   ON node(md5);
CREATE INDEX idx_node_model  ON node(model_folder);
CREATE INDEX idx_node_owner  ON node(owner);

CREATE TABLE download (             -- the idempotency ledger
  node_id       TEXT PRIMARY KEY REFERENCES node(node_id),
  local_path    TEXT NOT NULL,
  status        TEXT NOT NULL,      -- pending|complete|md5_mismatch|failed|skipped
  bytes         INTEGER,
  md5_actual    TEXT,
  attempts      INTEGER NOT NULL DEFAULT 0,
  last_error    TEXT,
  completed_utc TEXT
);
CREATE UNIQUE INDEX idx_download_path ON download(local_path);

CREATE TABLE run (                  -- one row per invocation
  run_id        TEXT PRIMARY KEY,
  command       TEXT NOT NULL,
  date_from     TEXT,
  date_to       TEXT,
  started_utc   TEXT NOT NULL,
  finished_utc  TEXT,
  outcome       TEXT,
  files_ok      INTEGER DEFAULT 0,
  files_failed  INTEGER DEFAULT 0,
  bytes_total   INTEGER DEFAULT 0
);

CREATE TABLE scan_cursor (          -- resumable enumeration
  filter_hash TEXT PRIMARY KEY,
  next_token  TEXT,
  exhausted   INTEGER NOT NULL DEFAULT 0,
  updated_utc TEXT NOT NULL
);
```

**Idempotency contract.** A node is downloaded iff it is not `gone`, there is no
`download` row with a *settled* status (`complete`, `skipped` = already on disk with
matching MD5, `duplicate` = same bytes already filed under a twin node id), **and** no
file at the computed destination path whose size and MD5 match the node. This makes the tool safe to interrupt and re-run at any point, while
leaving the *"is it already in Lightroom?"* question entirely to `--from`/`--to`, as
specified. The catalog (`.lrcat`) is never opened.

---

## 6. Device filing

The top-level folder is the **capture device model**, taken straight from
`contentProperties.image.model`. This is a transcription of recorded metadata, not an
inference — which has a consequence worth stating plainly: **an unknown model is not a
problem.** It cannot be misfiled, because the folder name makes no claim beyond what the
file itself reports. Unknown models are therefore auto-foldered and flagged, never
quarantined. Only the total absence of a model forces a file into `_Unsorted/`.

Separating Dan's photos from Dawn's falls out of this for free, given they have never
owned the same model, and keeps working when either of them upgrades.

### 6.1 Folder-name normalisation

`model_folder = normalise(model_string)`, applied in order:

1. If an explicit alias exists in config, use it verbatim and stop.
2. Strip leading/trailing whitespace.
3. Remove all whitespace (`iPhone 15 Pro Max` → `iPhone15ProMax`).
4. Drop any character outside `[A-Za-z0-9._-]` (handles `iPhone SE (2nd generation)` →
   `iPhoneSE2ndgeneration`, and any vendor punctuation in DSLR model strings).
5. Collapse repeated `.`/`-`/`_`; truncate to 64 chars.
6. If the result is empty → treat as *no model* → `_Unsorted/`.

Normalisation is **deterministic and stable**: the same model string always produces the
same folder, so re-runs never create a second folder for the same phone. Any change to
these rules is a breaking change requiring a documented migration, because it would
split an existing tree.

Collision guard: if two *different* model strings normalise to the same folder name, that
is a fatal config/data error reported with both source strings — never a silent merge.

### 6.2 Configuration (both parts optional)

```yaml
models:
  # Optional aliases: nicer folder names than normalisation produces.
  aliases:
    "iPhone SE (2nd generation)": "iPhoneSE2"
    "ILCE-7M3":                   "SonyA7III"

  # Optional owner map: drives REPORTING ONLY. No effect on the folder tree.
  owners:
    Daniel: ["iPhone 15 Pro Max", "iPhone 12 Pro", "iPhone X"]
    Dawn:   ["iPhone 14", "iPhone 11", "iPhone 8"]
```

Model strings are matched **case-insensitively on the exact trimmed value**. A model
listed under two owners is a config error (the disjoint-model premise is what makes the
owner report meaningful), but it is reported as an error in the *report*, not a refusal
to download — filing does not depend on it.

### 6.3 Resolution order

1. `image.model` present → `normalise()` → that folder. Reason `model_match`.
2. Node is the **motion half of a Live Photo pair** whose still has a folder → inherit
   it. Reason `pair_inherit`. *(Deterministic: the pair is an identity link. This rule
   is load-bearing, not a nicety — see below.)*
3. **Video with no folder yet → read the model from the downloaded file**
   (`com.apple.quicktime.model`, else `com.android.model`, else QuickTime `©mod`) →
   `normalise()` → that folder. Reason `file_model`. *(Added 2026-12-11.)* The clip is
   downloaded into `<root>/_apltr/staging/`, MD5-verified, read, then moved atomically
   into place via the normal collision policy. The model is stored in
   `node.file_model`, which scans never overwrite, so later scans keep filing it there.
4. Otherwise → `_Unsorted/`, `model_folder = NULL`, with a specific reason:
   - `no_exif_model` — no model field at all (screenshots, WhatsApp saves, downloads)
   - `video_no_model` — video with no model in Amazon's metadata **or** in the file
     (edited exports, WhatsApp saves, screen recordings)
   - `unnormalisable` — model string present but reduced to nothing by §6.1

> **VERIFIED 2026-12-05 — a `video.model` rule was specified here and has been deleted
> as dead code.** `contentProperties.video` has 16 fields and **none is `make` or
> `model`**; all 204 sampled videos reported no device. Standalone videos can therefore
> *never* be attributed by metadata. Of 204 videos, 157 are Live Photo motion files
> rescued by rule 2. *(2026-12-11: the remaining standalone clips are now rescued by
> rule 3 — the API has no model, but the files do.)*

Note what is *absent* from this list compared with an owner-name scheme: there is no
`unknown_model` quarantine reason, because an unrecognised model is handled by rule 1
like any other. There is still **no guessing** — no same-day clustering, no filename
inference, no upload-time proximity. A `--infer-from-day-cluster` flag is reserved and
is **off and unimplemented** in v1.

### 6.4 Model discovery reporting

`plan` and `report` always print a table of distinct `camera_model` values in the date
range, with file counts, byte totals, the folder each will normalise to, and the mapped
owner or `(unmapped)`. This is how a newly bought phone is noticed on run one rather
than six months later, and it is the intended means of harvesting the model strings for
retired handsets without anyone having to remember them.

### 6.5 Known behaviour (by design)

The tree answers *"which device captured this file"* — which is exactly what a
model-named folder claims. A photo Dawn AirDropped to Dan keeps her iPhone's model in
EXIF and files under her phone's folder; a photo Dan took on Dawn's phone files under
Dawn's phone. Both are correct readings of the metadata, and the model-named folder makes
that honest in a way an owner-named folder would not.

---

## 7. Live Photo pairing

### 7.1 ⭐ RESOLVED: pairing is EXACT, via child assets

> **VERIFIED 2026-12-05.** This section previously assumed Live Photo motion was
> probably absent from Amazon. **That was wrong.** Measured over 621 real nodes:
>
> | Measure | Count |
> |---|---|
> | Distinct filename stems | 462 |
> | Stems with BOTH a still and a video | **159** |
> | of those, HEIC + QuickTime specifically | **157** |
> | **Pairing rate vs HEIC stills** | **90.8%** (157/173) |
>
> The requirement is achievable. 173 `heic` against 176 `qt` was the giveaway.
>
> **AND BETTER THAN THAT (verified 2026-12-05 against the live API).** Amazon does
> *not* store a Live Photo as two sibling nodes. The motion video is a **child asset
> of the still's own node**:
>
> ```
> parent   kind=FILE,  image/heic,
>          childAssetTypeInfo=[{"assetType":"LIVE_VIDEO"}]
>          contentProperties.image.contentIdentifier = <Apple Live Photo UUID>
>   assets[0]  kind=ASSET, video/quicktime, extension "qt",
>              assetProperties.assetType = "LIVE_VIDEO",
>              own id / md5 / size, parents=[parent id],
>              createdBy = "Prime Photos iOS"
> ```
>
> So pairing is an **exact parent-child relationship** — no name matching, no
> timestamp tolerance, no ambiguity, nothing to get wrong. The 90.8% figure above was
> measured by flattening these assets out of the HAR and mistaking them for siblings.
>
> Two practical consequences:
> 1. **`asset=ALL` must be sent on `/search`** or the array is absent.
> 2. The asset's own `name` duplicates its parent's (`....heic`), so the motion
>    filename is derived from the parent's stem by us, not read from the API.
> 3. `type:(VIDEOS)` does **not** return Live Photo motion files — they are not
>    independent video nodes. Searching for videos will never find them.

**A warning about how this was nearly missed.** The first probe reported **0%** because
it required `duration <= 4 s` — and only **43 of 204** videos carry a `video` metadata
object at all, so the test silently rejected 79% of genuine pairs. The lesson is
specific and worth keeping: **never gate pairing on an optional field.** A condition
that reads as a harmless sanity check becomes a filter that discards the data.

### 7.2 Pairing algorithm — read the child assets

**The heuristic specified here previously (stem match + 10 s window + duration
ceiling) has been deleted.** It solved a problem that does not exist, and its
duration clause would have discarded 79% of real pairs. The implementation reads
the relationship Amazon already records:

```python
def live_assets(node) -> list[LiveAsset]:
    for raw in node.assets or []:
        if raw["assetProperties"]["assetType"] == "LIVE_VIDEO":
            yield LiveAsset(asset_id=raw["id"], parent_node_id=node.id, ...)
```

Each LIVE_VIDEO asset becomes its own row in the node cache, carrying
`parent_node_id` and `asset_type='LIVE_VIDEO'`. It inherits the parent's model folder
unconditionally (filing reason `live_asset_inherit`) — see §6.3 rule 2 — and is
downloaded by its own node id through the ordinary content endpoint.

Writing the motion file:

```
parent:  2026-11-28_19-14-10_644.heic
asset:   2026-11-28_19-14-10_644.heic   <- same name as parent, extension "qt"
on disk: 2026-11-28_19-14-10_644.MOV    <- stem from parent, qt -> MOV (see 9.1)
```

Both land in the same folder with the same basename. **Verified on disk 2026-12-05:**
`ftypqt  ` brand confirms the bytes are genuine QuickTime, so `.MOV` is an honest
relabel, not a conversion.

`live_photo_max_duration` is removed from config. Duration is recorded when present
(only ~21% of the time) and used solely in reporting.

### 7.3 Lightroom Classic caveat (must be in the README)

Lightroom Classic has no concept of a Live Photo. It will import `IMG_4821.HEIC` and
`IMG_4821.MOV` as two unrelated items and no setting changes that. Side-by-side storage
preserves the capability for Apple Photos, Immich, and future tooling, but inside
Lightroom you will see a still plus a short clip. Config option
`lightroom.motion_subfolder: "_Motion"` writes motion files one level deeper, inside
the date folder (`…/2026-03-14/_Motion/IMG_4821.MOV`), so importing the date folder
without subfolders picks up stills only, while the files remain on disk and
verifiable. **Default: `""`** (true side-by-side), matching the stated requirement.

---

## 8. Timestamps and the date folder

This is subtler than it looks and gets photos filed on the wrong day if done naively.

- `contentProperties.contentDate` is **UTC**.
- iPhone EXIF `DateTimeOriginal` is **local wall-clock time with no zone**, optionally
  accompanied by `OffsetTimeOriginal`.

> **VERIFIED 2026-12-05 — two traps here, both found in real data.**
>
> **Trap 1: Amazon stamps a fake `Z` on local times.** `dateTimeOriginal` reads
> `2026-01-29T19:32:43.000Z`, but that value is local wall-clock, not UTC. The same
> photo's `contentDate` was `2026-01-30T02:32:43.577Z` — genuinely UTC, 7 hours later,
> GPS in Utah. The zone suffix on `dateTimeOriginal` must be ignored.
>
> **Trap 2: `contentDate` means DIFFERENT THINGS for photos and videos.**
>
> | Node kind | `contentDate` is | the UTC value is |
> |---|---|---|
> | photo | genuine **UTC** | `contentDate` itself |
> | video | **local wall-clock** | `video.creationDate` |
>
> Proof: for clips shot in Riga (UTC+3 in May) and London (UTC+1 in May),
> `contentDate − video.creationDate` was exactly `+3h` and `+1h` — the local offset.
> For photos, `contentDate` equals the UTC filename on 490 of 507 nodes.
>
> Converting a video's `contentDate` as if it were UTC shifts it by a full offset and
> can move it to the wrong day. A Utah clip became 13:12 instead of 20:12 before this
> was caught.

Resolution order for the capture timestamp that drives the folder name:

1. `image.dateTimeOriginal` if present → **local wall-clock as-is**, zone suffix
   ignored. A photo taken at 23:30 local belongs in that day's folder regardless of
   UTC date. Covers **95.9%** of stills.
2. else `image.dateTimeDigitized`, same treatment.
3. **video nodes only:** `contentProperties.contentDate` → **as-is, no conversion**
   (it is already local). Tag `contentDate(video-local)`.
4. **video nodes only:** else `video.creationDate` (true UTC) → converted via the GPS
   zone if the node has a location, else the configured `local_timezone`.
5. **photo nodes:** else `contentProperties.contentDate` (true UTC) → converted via
   the GPS zone if available, else the configured `local_timezone`.
6. else `createdDate` (last resort) — flagged `weak_date` in the manifest.

### 8.1 GPS → timezone, for the fallback paths only

`contentProperties.image.location` / `.video.location` hold ISO 6709 coordinates
(`+40.306222-111.736625`), present on roughly half of all nodes.
`util/geo.py` resolves them to an IANA zone with `timezonefinder`, and the
offset is then correct for that date including DST.

This is needed **only** where no local wall-clock exists — a configured home timezone
would otherwise misfile anything shot abroad. Validated against ground truth: the Utah
coordinates give `America/Denver`, and converting that photo's UTC `contentDate`
reproduces its EXIF local time to the second.

Where GPS decided the zone, the source tag gains a `+gps` suffix so every such file is
auditable in the manifest. If `timezonefinder` is unavailable the lookup degrades to
the configured zone rather than failing.

Folder name uses `strftime(date_folder_format)` on that local timestamp.
**Confirmed format: `%Y-%m-%d` → `2026-03-14`**, which sorts chronologically everywhere.
The setting remains configurable, but `YYYY-MM-DD` is the decided default and the only
format the documentation assumes.

**File bytes are never modified.** Filesystem `mtime` (and `atime`) are set to the
resolved capture time — that is filesystem metadata, outside the file, and gives
Lightroom and Explorer a sane fallback ordering. No EXIF is written, ever.

---

## 9. Destination layout and collisions

### 9.1 Path construction

```
{root}/{model_folder | _Unsorted}/{YYYY}/{YYYY-MM-DD}/{original_name}
```

Worked examples:

```
D:/Photos/AmazonImport/
  iPhone15ProMax/2026/2026-03-14/IMG_4821.HEIC
  iPhone15ProMax/2026/2026-03-14/IMG_4821.MOV
  iPhone14/2026/2026-03-14/IMG_0193.HEIC
  iPhone12Pro/2023/2023-08-02/IMG_9981.HEIC
  SonyA7III/2026/2026-03-14/DSC01204.ARW
  _Unsorted/2026/2026-03-14/Screenshot 2026-03-14 at 09.14.22.PNG
```

`model_folder` comes from §6.1. `{YYYY}` is the year of the same local capture timestamp
that produces the date folder — never a separately-derived year, so the two can never
disagree across a New Year's Eve midnight. `original_name` is Amazon's stored filename,
sanitised only for characters Windows forbids (`< > : " | ? *` and control chars),
preserving the original extension and case.

> **VERIFIED 2026-12-05 — Amazon renames uploads.** Stored names are
> millisecond-precision capture timestamps, **not** the iPhone's `IMG_nnnn`:
>
> ```
> 2026-12-03_10-32-13_616.heic
> 2026-12-03_10-32-13_616.qt      <- its Live Photo motion component
> ```
>
> The original iPhone filenames are **not preserved by Amazon** and cannot be
> recovered. Three consequences:
>
> 1. Stem-based Live Photo pairing is *more* reliable than assumed — both halves share
>    a timestamp stem precise to the millisecond.
> 2. The §9.2 collision ladder becomes near-dead code. Keep it, but expect it never to
>    fire: a millisecond timestamp plus a per-device folder makes collisions
>    vanishingly unlikely.
> 3. **Amazon reports QuickTime as extension `qt`, not `mov`.** This is a label, not a
>    format difference — the bytes are a standard `.MOV`. Writing `.qt` to disk would
>    leave files that Windows and Lightroom do not recognise, so `layout.py` maps
>    `qt → MOV` on write. This is the **one permitted deviation** from Amazon's stored
>    name, it changes no bytes, and it is recorded in the manifest. All other
>    extensions are preserved verbatim.

Note that the year level is redundant information given the date folder, and is kept
deliberately: it stops any single directory from accumulating thousands of day folders,
which Explorer and Lightroom's folder panel both handle poorly.

### 9.2 Collision policy

If the computed path exists:

| Situation | Action |
|---|---|
| Existing file's size **and** MD5 match this node | Skip; record `skipped` (already have it) |
| Existing file differs, and belongs to a different node id | Append ` (apltr-2)`, ` (apltr-3)`… before the extension; record the rename in the manifest |
| Existing `.part` file | Delete and restart that file (no resume-within-file; simpler and safe) |

Never overwrite. Never delete anything but our own `.part` files.

Filename collisions are rarer under this layout than under an owner-based one: Apple's
`IMG_nnnn` counter wraps per device, and two different phones now write into two
different folders, so the common cross-phone clash disappears entirely. The remaining
case is one device's counter wrapping within a single day, which the suffix ladder
handles.

### 9.3 Path safety (`util/paths.py`)

- Windows long paths: prefix with `\\?\` for filesystem calls when the absolute path
  exceeds 255 chars.
- **Sync-folder guard:** refuse a destination root containing `OneDrive`, `Dropbox`,
  `Google Drive` or `iCloud Drive` path segments unless `--allow-synced-destination` is
  passed. (The project folder itself is inside OneDrive *and* Dropbox — this guard is not
  theoretical.)
- Free-space pre-check before each batch: require planned bytes + 10% headroom.
- Reject a root on a FAT32 volume (4 GB per-file limit would break 4K video).

---

## 10. Download engine

- **Concurrency:** `max_workers` (default **4**). Thread pool over a shared `httpx.Client`.
- **Rate limiting:** token bucket, default **8 requests/second** ceiling.
- **Retries** (`tenacity`): on connection errors, timeouts, 429, 500, 502, 503, 504 —
  5 attempts, exponential backoff 2→32 s with full jitter; honour `Retry-After`.
- **No retry** on 401/403: abort the run immediately with
  `Session expired. Run: apltr auth login`. Completed files stay complete; the run
  resumes exactly where it stopped.
- **Atomic write:** stream to `name.ext.apltr.part` in the destination folder, fsync,
  verify size and MD5, then `os.replace` to the final name. A crash can only ever
  leave a `.part`. If the final name has appeared in the meantime (another process),
  the download is discarded and reported failed rather than overwrite it.
- **MD5/size mismatch:** delete the `.part`, mark `md5_mismatch`/`size_mismatch`,
  continue. These statuses are not "settled", so re-running the window retries them;
  any failure makes the run exit `1`.
- **Ordering:** oldest-first by capture date, with Live Photo pairs scheduled adjacently
  so a partial run never splits a pair across sessions.
- **Graceful cancel:** Ctrl+C cancels queued files, lets in-flight ones finish,
  closes the run, exits 130. In-flight results that land on disk are recognised by
  MD5 on the next run.
- **Session expiry mid-run:** the 401 propagates out of the worker, queued files are
  cancelled, the run exits 3. Every completed file is already in the ledger.

---

## 11. CLI surface

### As implemented

```
apltr doctor                                                   [--config PATH]
apltr scan           --from DATE --to DATE                     [--config PATH]
apltr plan           --from DATE --to DATE [--model NAME]      [--config PATH]
apltr sync           --from DATE --to DATE [--model NAME] [--limit N]
                                           [--workers N] [--dry-run]
                                           [--rescan | --no-rescan] [--config PATH]
apltr verify         --from DATE --to DATE                     [--config PATH]
apltr gaps          [--from DATE --to DATE]                    [--config PATH]
```

`sync` re-scans the whole window first by default (late uploads); `--no-rescan`
scans only days never scanned before. `verify` checks integrity of downloaded files
**and** reports files in the window never downloaded and days never scanned.
`gaps` lists never-scanned days from run history, offline.

Dates are `YYYY-MM-DD`; **`--to` is inclusive** (`--to 2026-07-31` covers all of
31 July). `--config` is per-command, not global.

### Specified but NOT built

Recorded so the gap is visible rather than assumed working:

| surface | status |
|---|---|
| `auth login` / `auth status` | **not built, and not needed** — cookies are read from Firefox per run (§4.1), so there is no login step to drive |
| `probe` | **not built** — its purpose was served by the Phase 0 scripts in `tools/` |
| `report` | **not built** — per-run manifests (§13) cover the need so far |
| `--owner NAME` | **not built**; use `--model`, which is what actually names a folder |
| `--type photo\|video\|all` | **not built** |
| `--refresh` (scan), `--deep` (verify), `--root` (sync) | **not built** |
| `--log-level`, `--json`, `--version` | **not built** |

### Worked examples

```powershell
apltr sync --from 2026-07-01 --to 2026-07-31                   # all of July 2026
apltr sync --from 2026-07-04 --to 2026-07-04                   # a single day
apltr plan --from 2026-07-01 --to 2026-09-30                   # a quarter, no download
apltr sync --from 2026-07-01 --to 2026-09-30 --model iPhone14  # one device
apltr sync --from 2026-07-01 --to 2026-07-31 --limit 10        # first ten files
apltr sync --from 2026-07-01 --to 2026-07-31 --dry-run         # paths only
apltr verify --from 2026-07-01 --to 2026-07-31                 # re-hash on disk
```

### Command contracts

| Command | Reads | Writes | Network |
|---|---|---|---|
| `auth login` | browser cookie store / stdin | keyring | 1 validation call |
| `doctor` | config, keyring, destination | – | endpoint discovery + 1 probe call |
| `probe` | – | – (report only) | sampled node listing |
| `scan` | – | `node`, `scan_cursor` | paginated listing |
| `plan` | `node` cache | – (report only) | none (offline if cache fresh) |
| `sync` | `node` cache | media files, `download`, `run` | content fetches |
| `verify` | `download`, files on disk | `download.status` | none |
| `report` | `node`, `download`, `run` | CSV/JSONL | none |

`sync` re-scans the requested range before downloading (see above).
Dates accept `YYYY-MM-DD`, and `--to` is **inclusive** of that local day (internally
the bound is exclusive at the following local midnight, which is the same thing).

`--model` filters on the normalised folder name (one value), so
`apltr sync --from 2026-01-01 --to 2026-03-31 --model iPhone14` pulls just Dawn's
current phone. *(`--owner`, sugar for the models mapped to an owner, is not built.)*

### Exit codes

`0` success · `1` partial (some files failed, missing or never downloaded; details on
screen and in the manifest) · `2` bad arguments or config · `3` auth required/expired
(Firefox has no Amazon cookies, or Amazon returned 401/403) · `4` destination unusable
(cloud-sync folder, full, cannot be created) · `5` API contract breakage **or an
incomplete scan** · `130` cancelled. All as implemented.

---

## 12. Configuration file

```yaml
# apltr.yaml  (searched: --config PATH, else ./apltr.yaml or ./apltr.yml in the
#              CURRENT directory; nothing else. Unknown keys are an error.)
region: uk                           # uk | us

destination:
  root: "D:/Photos/AmazonImport"
  date_folder_format: "%Y-%m-%d"     # decided; sorts chronologically
  unsorted_folder: "_Unsorted"
  allow_synced_destination: false
  year_level: true                   # {root}/{model}/{YYYY}/{date}/

models:
  # Both sub-sections are OPTIONAL. Filing works with neither:
  # an unseen model simply gets its own normalised folder.
  aliases:
    "iPhone SE (2nd generation)": "iPhoneSE2"
  owners:                            # REPORTING ONLY - no effect on the tree
    Daniel: ["iPhone 15 Pro"]
    Dawn:   ["iPhone 14"]

media:
  include_photos: true
  include_videos: true               # standalone videos: in scope
  include_live_video: true           # Live Photo motion components
  rename_qt_to_mov: true             # Amazon says "qt"; Windows/Lightroom want ".MOV"

timestamps:
  local_timezone: "Europe/London"    # validated at load; fallback path only

transfer:
  max_workers: 4
  requests_per_second: 8             # 0 disables the limiter
  chunk_size_bytes: 1048576
  verify_md5: true

lightroom:
  motion_subfolder: ""               # "" beside the still; "_Motion" one level down
```

There are **no** environment-variable overrides and **no** `logging:` section (both
were in the original design, neither was built). Secrets never appear here.

---

## 13. Logging, manifests and observability

- **Console:** `rich` progress — files done/total, bytes, current file, ETA, live counts
  of ok/skipped/failed.
- **Log file:** *not built.* Output is console only. (Designed: rotating, 10 MB × 5,
  with cookie redaction.) Nothing in the package logs or prints a cookie value.
- **Per-run manifest:** `<root>/_apltr/manifests/<run_id>.csv` with columns
  `node_id, name, local_path, camera_model, model_folder, owner, filing_reason,
  media_kind, capture_local, content_date_utc, size, md5_expected, md5_actual,
  pair_node_id, status, error`.
- **Unsorted report:** `<root>/_Unsorted/_why.csv`, regenerated each run, so a manual
  filing session has everything needed in one place.
- **Model report:** *not built* — `apltr plan` and `apltr scan` print the per-folder
  table on screen instead.
- **`--json`:** *not built.*

---

## 14. Testing strategy

| Layer | Approach |
|---|---|
| `api/client.py` | `respx`-mocked responses built from **real captured fixtures** (sanitised) — the one place schema drift must be caught |
| `api/filters.py` | Pure unit tests on generated filter strings, incl. the 8-parameter cap |
| `filing/device.py` | Table-driven: every reason code, alias precedence, normalisation of spaces/parens/punctuation, 64-char truncation, two models normalising to one folder (must fail loudly), empty-after-normalisation, owner-map overlap warning |
| `attribute/livephoto.py` | Pairing matrix: happy pair, no motion, duplicate stems, duration just over threshold, timestamp just outside window, ambiguous ties |
| `util/timestamps.py` | DST boundaries, missing `dateTimeOriginal`, 23:30-local-vs-UTC day flip, `weak_date` fallback |
| `download/layout.py` | Collision ladder, illegal Windows characters, >260-char paths, synced-folder guard, year/date folder agreement across a New Year midnight |
| `download/fetcher.py` | Injected fake transport: MD5 mismatch, truncated stream, 401 mid-run, 429 backoff, SIGINT |
| Idempotency | Integration test: run twice over a fixture set, assert second run transfers 0 bytes |
| End-to-end | Manual, against the real account, small date range, in Phase 0/2 |

Coverage target 85% on everything except `api/client.py` (network-bound by nature).

---

## 15. Security and operational notes

- Cookies are read from Firefox's profile on each run via a temporary copy (deleted
  at once), kept in memory only, and never written, printed or logged. They are sent
  only over HTTPS to Amazon-owned hosts: the content host discovered from
  `/account/endpoint` is checked against an allow-list first, and httpx strips the
  `Cookie` header on every redirect. Only cookies for the region domain and its true
  subdomains are read (not look-alikes such as `notamazon.co.uk`).
- `.gitignore` covers `.apltr/`, `*.db*`, `*.har`, `.venv/`. **`apltr.yaml` is
  committed** — it holds paths and first names but no secrets.
- File names from Amazon are sanitised into a single path component (separators,
  `..`, reserved device names), and `dest_path` asserts the result is inside the
  destination root.
- **Read-only by construction:** no `POST`, `PATCH`, `PUT` or `DELETE` to Amazon is
  implemented anywhere in `api/client.py`. This is enforced by a unit test that asserts
  the module contains no mutating HTTP verbs.
- These are undocumented endpoints. Amazon's Conditions of Use discourage automated
  access; this is personal use of one's own data at a low request rate with no
  circumvention of rate limits. A deliberate decision, worth making consciously.
- The tool never deletes or modifies anything in Amazon Photos, and locally deletes only
  its own `.part` files.

---

## 16. Lightroom Classic import procedure

1. Run `apltr sync --from … --to …`.
2. Check the run summary: 0 MD5 mismatches, and review `_Unsorted/_why.csv`.
3. **File → Import Photos and Video** (`Ctrl+Shift+I`).
4. **Source** (left): the destination root, one device folder, one year or one date
   folder. Tick **Include Subfolders**.
5. **Choose `Add`** (top centre) — not Copy as DNG, Copy or Move.
6. Confirm the **Destination panel disappears**. That is the structural guarantee:
   under `Add`, Lightroom indexes files in place and has no say in their folder.
7. **File Handling** (right): tick **Don't Import Suspected Duplicates**. Previews
   *Minimal* or *Embedded & Sidecar* for speed.
8. Import. Lightroom mirrors the on-disk tree, so the top level is a per-phone view,
   and `apltr plan`'s model table shows which folders are new since last time.
   `_apltr/` is ignored automatically — it contains only CSVs.

**`Add`, not `Copy`, is a correctness requirement, not a preference.**
Copy with *Organize by date* re-derives every folder from Lightroom's own reading of
the file, and Lightroom cannot organise by camera model at all — so it would discard
the device split that is this tool's entire purpose, and re-expose the video timezone
risk below.

### 16.1 Why the video timezone risk is real

Verified by reading the atoms of a downloaded `.MOV` (2026-12-05). The file carries
**both** timestamps:

```
com.apple.quicktime.creationdate = 2026-01-29T19:32:43-0700   local time, WITH offset
moov/mvhd creation_time          = 2026-01-30 02:32:43 UTC    the UTC instant
ISO6709 location                 = +40.3062-111.7366          Utah
```

A reader that takes `mvhd` and treats it as local puts a 19:32 capture on the **next
day**. Lightroom Classic's video timezone handling has historically been
inconsistent across versions, and this is not hypothetical: the user's previous
USB-based workflow split **three Live Photo pairs** across day folders in the test
windows, on exactly this boundary.

Under `Add` the folder is ours and already verified (§8). Lightroom may still
*display* a shifted capture time for some clips, which affects sort order and
date-based smart collections but **not** file location. This is a display concern,
not a filing one.

### 16.2 HEIC

Lightroom Classic 15 reads HEIF/HEIC natively; no Microsoft Store extensions are
required. Older Lightroom Classic versions on Windows do need the Microsoft **HEIF
Image Extensions** and **HEVC Video Extensions**.

### 16.3 Live Photos

Lightroom Classic has no Live Photo concept and imports the still and the motion
clip as two unrelated items (§7.3). Controlled by `lightroom.motion_subfolder`:
`""` places motion beside its still, `"_Motion"` one level deeper so that importing
a date folder picks up stills only. EXIF capture dates, camera model, lens and GPS
all come from the untouched original, so Lightroom's metadata handling needs no help
from us.

---

## 17. Phase 0 — COMPLETE (2026-12-05)

Answered against the live account from a Firefox HAR (246 requests, 621 nodes).
Full detail in **`docs/PHASE0-FINDINGS.md`**; this spec has been corrected throughout.

| # | Question | Answer |
|---|---|---|
| 1 | Do cookies and the endpoints work? | **Partly.** Cookies alone 401 everywhere. Needs `x-amz-clouddrive-appid` + `x-amzn-SessionId` headers. No bearer token, no OAuth. §4.1 rewritten |
| 2 | What camera models exist? | `iPhone 15 Pro` (Dan, all HEIC), `iPhone 14` (Dawn, all JPEG), `HERO12 Black` (GoPro), plus iPhone 4/5/6/7/8 and an `E6`. Models are disjoint as promised. **A sample, not a census** |
| 3 | **True Live Photo pairing rate?** | **90.8% of HEIC stills (157/173). Achievable.** §7.1 rewritten — the first probe's 0% was my own measurement error |
| 4 | Is `md5` populated? | **Yes, 621/621 (100%).** Verification is universal |
| 5 | Is `dateTimeOriginal` present? | **95.9% of stills (400/417).** UTC fallback needed ~4% of the time, as designed |

Sections 4.1, 4.3, 4.4, 6.3, 7.1, 7.2, 9.1 and 12 were corrected as a result, and a
specified `video.model` rule was deleted as dead code.

### Phase 0 open questions — all closed

| # | Open question | Outcome |
|---|---|---|
| O-1 | Exact Live Photo pairing key? | **Closed.** Motion is a **child ASSET node** of its still with `assetProperties.assetType == "LIVE_VIDEO"` — an exact parent-child relationship, not name matching. §7.1/§7.2 rewritten |
| O-2 | Write `.qt` as `.MOV`? | **Closed.** Bytes confirmed genuine QuickTime (`ftypqt`); `.MOV` written. Lightroom import still to be exercised by the user |
| O-3 | True library size and date span | **Closed enough.** Incremental gap-filler, not a bulk migration (PRD §3a); windows are scanned on demand |
| O-4 | Does `content?download=true` return the **original**? | **Closed — yes.** 70 files downloaded across four windows, 0 MD5 mismatches, and **32/32 byte-identical** to files imported over USB years ago. Confirmed three independent ways: Amazon's own MD5, a phone-direct transfer via Blip, and a full-day comparison against the existing Lightroom tree |

### Open now

| # | Question | Blocks |
|---|---|---|
| N-1 | Lightroom Classic 15 import of this tree under `Add` — does it display `.MOV` capture times correctly (§16.1)? | Nothing structural; user is testing in a scratch catalogue |
| ~~N-2~~ | ~~Attribute standalone videos from the file's own `com.apple.quicktime.model`?~~ | **Closed 2026-12-11 — implemented**, §6.3 rule 3 |
