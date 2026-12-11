# PRD — Amazon Photos → Lightroom Importer

**Project codename:** `apltr` (Amazon Photos to LightRoom)
**Author:** Dan
**Status:** v0.3.0 — feature complete for phases 0–3
**Date:** 2026-12-05 · reviewed 2026-12-11

---

## 1. Problem statement

Two iPhones (Daniel's and Dawn's) auto-upload to a single shared Amazon Photos
library. Amazon Photos is an effective capture-and-hoard destination but a poor
archive: its web UI offers no reliable way to pull a *date-bounded* set of
**original, unmodified** files, it cannot separate photos by which phone took
them, and bulk downloads arrive as unsorted ZIP batches that discard any useful
folder structure.

The result is that the family's real photo library lives only in Amazon's cloud,
while the curated, edited, long-term library lives in Adobe Lightroom Classic on
a local PC. Getting content from the former into the latter is currently a manual,
error-prone chore, so it does not happen.

## 2. Goals

1. **Pull originals, not derivatives.** Byte-for-byte identical to what the iPhone
   uploaded — full resolution, original container (HEIC/JPEG/MOV/MP4), every EXIF,
   IPTC, XMP and maker-note field intact, verified by MD5 against Amazon's own
   recorded checksum.
2. **Date-bounded, repeatable runs.** `--from` / `--to` are the primary control so
   content already imported into Lightroom is never fetched again.
3. **File by capturing device.** The top-level folder *is* the EXIF camera model
   (`iPhone15ProMax/`), which separates Daniel's and Dawn's photos as a side effect —
   they have never owned the same model. The path is a restatement of recorded metadata
   rather than an inference, so misfiling is structurally impossible.
4. **Preserve Live Photo capability.** Where Amazon holds both components, keep the
   still and its paired motion file together, same folder, same basename.
5. **Lightroom-Classic-ready on disk.** A clean `model/year/date` tree that can be
   pointed at with Lightroom's *Add* import without any further shuffling.
6. **Safe to run repeatedly.** Resumable, idempotent, never overwrites, never deletes
   anything locally or in Amazon Photos.

## 3. Non-goals

- Not a two-way sync. **Read-only** against Amazon Photos; the tool never uploads,
  edits, moves, trashes or renames anything in the cloud.
- Not a backup product. It is an extraction and staging tool.
- Not a Lightroom plug-in. It does not write to or read the `.lrcat` catalog, drive
  Lightroom's import, or create collections. (Catalog-aware de-duplication was
  explicitly deselected in favour of date-range control.)
- **Does not modify image or video files in any way** — no EXIF rewriting, no XMP
  sidecar generation, no format conversion, no HEIC→JPEG/DNG transcoding. Capturing
  device — and therefore ownership — is expressed *purely by folder path*.
- No face recognition, no AI tagging, no album reconstruction (album export is in the
  backlog, §12, and not wanted).
- No GUI. CLI only.

## 3a. How this will actually be used

Dan has been pulling photos and videos off both phones over USB for years, so the
historical library is already in Lightroom. **This tool is for filling recent gaps and
running incrementally**, not for migrating 102,541 items. Consequences:

- Date windows will typically be days or weeks, not years. The 227 GB of video in the
  account is largely already on disk and will not be re-pulled.
- Per-run volumes are small, so throughput is not a design concern; correctness,
  idempotency and never re-downloading are.
- Old camera models will rarely or never appear in a window, which is why mapping them
  was dropped.

## 4. Users

| User | Needs |
|---|---|
| Dan (primary, technical) | Runs the CLI, owns configuration, imports into Lightroom Classic |
| Dawn (indirect) | Her photos end up cleanly separated, under her phones' model folders |

## 5. User stories

- **US-1** — As Dan, I run `apltr sync --from 2026-01-01 --to 2026-03-31` and get every
  photo and video captured in Q1 2026, filed by capture device and date, with nothing
  from outside that window.
- **US-2** — As Dan, I can tell at a glance which phone took a file, because it sits
  under that phone's model folder (`iPhone14/`), without opening a single file. Since
  Dawn and I have never shared a model, that tells me whose it is too — and it stays
  correct as we upgrade handsets, with no config change.
- **US-3** — As Dan, when a download is interrupted (laptop sleeps, cookie expires,
  Wi-Fi drops), re-running the same command resumes and does not re-fetch completed
  files.
- **US-4** — As Dan, I can run `apltr plan --from … --to …` to see exactly what *would*
  be downloaded, how many files, how many GB, and how they break down by model, owner
  and month, before committing any bandwidth.
- **US-5** — As Dan, files carrying no camera model at all (screenshots, WhatsApp
  saves, web downloads) are still fetched, but parked in `_Unsorted/` with a CSV
  explaining why, so I can file them by hand rather than discover them misfiled in two
  years' time.
- **US-6** — As Dan, when I open a Live Photo's folder I find `IMG_4821.HEIC` and
  `IMG_4821.MOV` side by side, so the motion component is never orphaned.
- **US-7** — As Dan, I can verify months later that what is on my disk is exactly what
  Amazon holds, via `apltr verify`.

## 6. Functional requirements

### FR-1 Authentication
- Authenticate with Amazon session cookies harvested from a logged-in desktop browser.
- Support **UK (amazon.co.uk) accounts as the primary target**, with region
  configurability; cookie names and content endpoints are region-specific.
- Discover API endpoints dynamically rather than hardcoding regional hostnames.
- ~~Store cookies in the OS credential store~~ — *superseded:* cookies are read
  from Firefox on each run and never stored at all, which is stronger. Never in the
  repo, logs or output.
- Detect expiry mid-run, stop cleanly with a clear re-authentication instruction, and
  leave the run resumable.

### FR-2 Inventory / indexing
- Enumerate the library server-side, filtered by capture date and asset type.
- Cache full node metadata locally (SQLite) so that planning, attribution and
  reporting need no further network calls.
- Exclude trashed, pending and unavailable nodes.
- Handle pagination and large result sets without loading everything into memory.
- **Prove the enumeration is complete** (added 2026-12-11): a scan that returns fewer
  files than Amazon's own reported total fails, and its window is not credited.
- **Re-enumerate on every sync** (added 2026-12-11): phones upload late, so a window
  scanned once is not a window known forever. Measured: ~20% of files arrive a day
  or more after capture, ~11% a month or more.
- Notice files deleted from Amazon since they were cached, and do not download them.

### FR-3 Device filing and owner mapping
- The top-level folder is derived directly from `contentProperties.image.model`, via a
  configurable alias table for the folder name (`iPhone 15 Pro Max` → `iPhone15ProMax`).
- **Unrecognised models are auto-foldered, not quarantined.** An unknown model is still
  a recorded fact, so it gets its own folder and is flagged in the run report. A new
  phone, a borrowed camera or a DSLR therefore files itself correctly on first run with
  no config change. This is safe precisely because the folder is not a guess.
- A motion file paired to a still inherits that still's model folder — a deterministic
  identity link, not a heuristic. Necessary because videos frequently carry no model
  metadata of their own.
- **Standalone videos are filed by the model recorded inside the file**
  (`com.apple.quicktime.model`), read after download, because Amazon's API has none
  for video. Same folder as that phone's stills. *(Added 2026-12-11, open question 9.)*
- Only files with **no camera model whatsoever** — in Amazon's metadata *or*, for
  video, in the file — go to `_Unsorted/`, with a reason code.
- An optional `model → owner` map drives **reporting only** ("Dawn: 1,240 files"). It
  has no effect on the folder tree, and a missing entry is a warning, never an error.

### FR-4 Download
- Fetch the original asset stream, not a thumbnail, preview or re-encode.
- Verify each file's MD5 against the server-recorded checksum; quarantine mismatches.
- Atomic writes (`.part` → rename) so an interrupted run never leaves a truncated file
  that looks complete.
- Never overwrite an existing file; collision policy is deterministic and documented.
- Concurrency and rate limiting with exponential backoff and jitter.
- Set filesystem timestamps from capture date (filesystem metadata only — the file's
  own bytes are untouched).

### FR-5 Output layout
```
<root>/
  iPhone15ProMax/2026/2026-03-14/IMG_4821.HEIC   <- Dan's current phone
  iPhone15ProMax/2026/2026-03-14/IMG_4821.MOV    <- its Live Photo motion component
  iPhone14/2026/2026-03-14/IMG_0193.HEIC         <- Dawn's phone
  iPhone12Pro/2023/2023-08-02/IMG_9981.HEIC      <- Dan's retired phone
  _Unsorted/2026/2026-03-14/Screenshot.PNG       <- no camera model in metadata
```
- Top level is the **capture device model**, normalised to a safe folder name.
- Date folder format is **`YYYY-MM-DD`** (`%Y-%m-%d`), so folders sort chronologically
  in Explorer, Lightroom and everything else.
- Date derives from **local capture time**, not UTC, so photos land on the day they
  were actually taken.
- A model owned by both people over time is impossible here by premise; if it ever
  happened the model folder would still be correct, and the owner report would flag the
  overlap rather than silently pick a side.

### FR-6 Reporting
- `plan` produces a dry-run summary: counts and bytes by model, owner, type and month.
- Every run writes a CSV/JSONL manifest: Amazon node id, local path, model folder,
  owner, reason code, MD5, capture timestamp, result.
- `verify` re-checks on-disk files against the cached manifest, **and** reports any
  file in the window that has never been downloaded and any day never scanned.
- `doctor` checks configuration, credentials, destination path, free space and
  endpoint reachability.

## 7. Non-functional requirements

| # | Requirement |
|---|---|
| NFR-1 | Python 3.12+ CLI, runs on Windows 11 (dev machine has 3.14.5); no OS-specific code paths beyond credential storage and long-path handling |
| NFR-2 | Read-only against Amazon. No endpoint that mutates state is ever called |
| NFR-3 | Resumable and idempotent: re-running an identical command converges, does no redundant work, and is safe to cancel at any moment |
| NFR-4 | Polite client: bounded concurrency, respects `Retry-After`, backs off on 429/5xx |
| NFR-5 | No secrets in the repo, in logs, or in error output; cookie values redacted |
| NFR-6 | Destination guard: refuses a root inside OneDrive/Dropbox/Google Drive unless explicitly overridden, and pre-checks free space |
| NFR-7 | Windows long paths (>260 chars) handled |
| NFR-8 | Deterministic: same inputs → same tree, same filenames |
| NFR-9 | Unit-testable without network; HTTP layer mockable |

## 8. Success metrics

- A Q1 download of several thousand files completes with **0 MD5 mismatches**.
- **100%** of files carrying a camera model land in a folder matching that model
  exactly — mechanically verifiable, since it is a transcription rather than a
  judgement — and every distinct model found is listed in the run report.
- **0** files filed under the wrong device.
- Lightroom Classic imports the resulting tree with correct capture dates and camera
  metadata on every file, with no "missing metadata" or date-fallback warnings.
- Re-running a completed date range downloads 0 bytes.
- 100% of Live Photo pairs present in Amazon arrive together in the same folder.

### Measured, 2026-12-05/06

| Metric | Target | Actual |
|---|---|---|
| MD5 mismatches | 0 | **0** across 70 files / 4 windows |
| Download failures | 0 | **0** |
| Byte-identical to files imported over USB years ago | — | **32 / 32** |
| Live Photo pairs split across folders | 0 | **0** (0 stems in >1 folder) |
| Re-download of a completed window | 0 bytes | **0 bytes**; and when forced, an identical hash set, 0 renamed, 0 relocated |
| Files filed under the wrong device | 0 | **0** |

The USB comparison turned up **three pairs that the old workflow had split** across
day folders — a defect in the previous process, not in this tool, which files both
halves together. Still outstanding: the Lightroom import itself, which Dan is
testing in a scratch catalogue.

## 9. Key risks

| Risk | Severity | Mitigation |
|---|---|---|
| **No official Amazon Photos API.** Everything relies on undocumented internal Drive v1 endpoints | High | Isolate all endpoint knowledge behind one client module; `doctor` command detects breakage early; pin a known-good schema and fail loudly, not silently |
| ~~Live Photo motion components may not exist in Amazon~~ | ~~High~~ | **RESOLVED 2026-12-05: 90.8% of HEIC stills are paired (157/173). Requirement is achievable.** ⚠ An earlier caveat here claimed Dawn's iPhone 14 uploads JPEG only and discards Live Photos — **that was wrong and is retracted (F-8).** Her phone produced paired motion files at 70–100% from January to September 2026; pairing then drops to 0% for October and November. Cause unknown and **not** the camera format setting. Do not change that setting on account of it |
| Cookie expiry during long runs | Medium | Detect 401 immediately, exit cleanly, resume on re-auth |
| ~~**Does the content endpoint actually serve originals?**~~ | ~~High~~ | **RESOLVED 2026-12-05 — yes, byte-exact.** Confirmed three independent ways: Amazon's own recorded MD5 on every file; a phone-direct transfer via Blip; and a full-day comparison against files imported over USB years ago (32/32 identical). This was the highest-risk unknown and it is closed |
| Amazon discards original iPhone filenames, storing timestamp names instead | Low | Confirmed and harmless: `2026-12-03_10-32-13_616.heic`. Millisecond stems make Live Photo pairing and collision avoidance easier, not harder |
| Terms of Service: Amazon's Conditions of Use discourage automated/scripted access | Medium | Personal use, own data, read-only, low request rate, no evasion of rate limits. Worth a conscious decision before building |
| **Video device metadata never exists in Amazon's API.** Confirmed: `contentProperties.video` has no `make`/`model` field at all | Medium | Live Photo motion inherits its still's folder (157 of 204 videos); the remaining ~45 standalone clips go to `_Unsorted/` by design. **Reopened 2026-12-06 (F-12):** the *downloaded files* do carry `com.apple.quicktime.model`, so clips are attributable after all. **RESOLVED 2026-12-11:** the model is read from the downloaded file and the clip filed by it (open question 9) |
| **Lightroom may re-derive dates from `.MOV` files and misfile them.** The files carry both a local time with offset and a UTC instant; Lightroom Classic's video timezone handling has historically been inconsistent | Medium | **Import with `Add`, never Copy-with-date-organise.** Under `Add` the Destination panel disappears and Lightroom has no say in the folder. Copy would also discard the model-first tree, since Lightroom cannot organise by camera model at all. SPEC §16 |
| AirDropped/shared photos retain the *originating* device's model | Low | Documented, and arguably desirable: the tree answers "which phone took it", which is exactly what a model-named folder claims to mean |
| Large libraries mean long runs and significant disk | Low | `plan` gives byte estimates up front; free-space pre-check |

## 10. Open questions for Dan

1. ~~The model list.~~ **Closed.** Phase 0 found `iPhone 15 Pro` (Dan, HEIC),
   `iPhone 14` (Dawn, JPEG), `HERO12 Black`, plus `iPhone 4/5/6/7/8` and an `E6`.
   Dan's decision: **don't map the old handsets** — those years were already pulled
   over USB, so they will never be downloaded by this tool. They still auto-folder
   correctly if one ever turns up in a date window.
2. ~~Date folder format.~~ **Resolved: `YYYY-MM-DD`.**
3. ~~Album membership.~~ **Closed 2026-12-11 — not wanted.** Moved to the backlog
   (§12). Album names are not EXIF and are not exported.
4. **Standalone videos.** Confirmed in scope. Note Prime includes unlimited photo
   storage but only 5 GB of video, so there may be far fewer than expected — or there
   may be a paid plan in play.
5. ~~Lightroom + HEIC.~~ **Closed.** Lightroom Classic 15 reads HEIF/HEIC natively,
   confirmed by Dan. No `doctor` check needed and no Microsoft Store extensions
   required. Dan will validate the downloaded tree in a throwaway LR catalogue.

6. **⚠ Dawn's Live Photo motion stopped in October 2026.** Her stills still upload
   fine; the motion halves vanished at a clean break between September and October.
   Jan–Sep ran at 70–100% paired, October and November at 0%. Your phone is unaffected
   throughout, so it is not an Amazon or account change — it is her device, around
   October. Most likely the **Live Photos toggle in the Camera app**, or an iOS/Amazon
   app update. Everything before October is intact and recoverable; anything since has
   no motion to recover.

   *(Correction: I earlier blamed "Most Compatible" forcing JPEG. That was wrong — her
   stills were always JPEG, and carried motion fine for nine months. Please ignore that
   advice; don't change the format setting on account of it.)*
7. **Lightroom and Live Photos — for Dan's catalogue experiment.** Lightroom Classic
   does **not** understand Live Photos. It imports the HEIC and the MOV as two unrelated
   items; no setting pairs them. Both options are now implemented, so the experiment can
   go either way without further work:

   - `lightroom.motion_subfolder: ""` (default) — motion sits beside its still
   - `lightroom.motion_subfolder: "_Motion"` — motion goes one level deeper, so
     importing the date folder picks up stills only

   Either way the files stay on disk and remain MD5-verifiable.

8. ~~**Add or Copy when importing?**~~ **Closed 2026-12-06 — use `Add`.** This is a
   correctness requirement, not a preference, for two independent reasons:

   - Lightroom **cannot** organise by camera model, only by date. Copy with
     *Organize by date* would therefore discard the device split entirely — the whole
     point of the tool.
   - Copy re-derives each folder from Lightroom's own reading of the file. For `.MOV`
     files that is genuinely risky: they carry both a local time with offset
     (`2026-01-29T19:32:43-0700`) and a UTC instant (`2026-01-30 02:32:43`), and
     Lightroom Classic's video timezone handling has historically been inconsistent.
     Picking the wrong one moves a 19:32 capture to the next day — exactly the defect
     found in the old USB-imported tree.

   Under `Add`, Lightroom's Destination panel disappears and it has no say in the
   folder. Step-by-step procedure in SPEC §16 and the README.

   Residual, non-structural: Lightroom may still *display* a shifted capture time for
   some clips, affecting sort order and date-based smart collections but not file
   location. Dan is checking this in a scratch catalogue.

9. ~~Should standalone videos be attributed from the file instead of the API?~~
   **Closed 2026-12-11 — yes, implemented.** Amazon's API has no `make`/`model` for video nodes, which
   is why standalone clips land in `_Unsorted`. But the downloaded files **do** carry
   `com.apple.quicktime.model` — `"iPhone 15 Pro"`, `"iPhone 14"` (F-12). Reading it
   after download would empty `_Unsorted` of clips and complete the original "sort into
   mine and Dawn's" requirement for video as well as stills.

   How: a video Amazon cannot file is downloaded to `<root>/_apltr/staging/`, verified,
   its `moov` metadata read (`apltr/util/qtmeta.py`, pure Python, read-only), and the
   file moved atomically into its model folder. The model is stored in the ledger
   (`node.file_model`) so re-scans keep it there; filing reason `file_model`. Clips
   with no model inside (edited exports, WhatsApp saves) stay in `_Unsorted`.
   Checked against 600+ real clips: every one carrying the key was read correctly.
   Videos downloaded *before* this change are not moved.

## 11. Delivery phases

| Phase | Deliverable | Exit criteria |
|---|---|---|
| **0 — Recon** | `auth`, `doctor`, `probe` | Authenticates against the real account; reports true HEIC/MOV pairing rate and the set of distinct camera models present. **This phase decides whether Live Photo motion is achievable at all** |
| **1 — Index & plan** | `scan`, `plan` | Full metadata cached locally; dry-run report accurate by model/owner/type/month with byte totals; every distinct camera model in the library enumerated |
| **2 — Download** | `sync`, `verify` | Date-bounded download of originals with MD5 verification, resume, Live Photo pairing, model-folder filing, `_Unsorted` quarantine |
| **3 — Polish** | `report`, docs, tests | Manifests, CSV reports, README covering the Lightroom import procedure, test suite green |
| **4 — Optional** | Scheduled incremental runs | Only if wanted after phase 3 |

### Status, 2026-12-11 (v0.3.0)

| Phase | State |
|---|---|
| 0 — Recon | **Complete.** All five questions answered, all open items closed (SPEC §17) |
| 1 — Index & plan | **Complete.** `scan`, `plan`, `gaps`. Scans now verified complete against Amazon's `count` |
| 2 — Download | **Complete and verified.** `sync`, `verify`; ~11,000 files downloaded to date, 0 mismatches |
| 3 — Polish | **Complete.** Manifests, `_Unsorted/_why.csv`, docs, 123 tests green (incl. end-to-end sync, late-upload, resume and deletion tests) |
| 4 — Optional | Not started |

Deliberately not built, because nothing has needed them: `report`, `--json`,
`--owner`, `--type`, `--since-last-run`, a log file, `models.csv`. SPEC §0 lists
every place the code departs from the original design.

**Added 2026-12-11:** standalone videos filed by the model inside the file (open
question 9).

**Review 2026-12-11** — a top-to-bottom review against this PRD found and fixed:

| Finding | Effect before the fix |
|---|---|
| `sync` never re-scanned a day once scanned | **Photos uploaded after a window was first synced were silently never downloaded.** Now re-scans every run |
| Paging was trusted blindly | A short or shifting page sequence would have been credited as a complete window. Now checked against `count` |
| Session expiry was caught per file | Every remaining file "failed" with 401, exit 1. Now stops cleanly, exit 3 |
| Ctrl+C waited for the whole queue | Cancel did not cancel. Now finishes in-flight files only, exit 130 |
| Firefox `-wal` not read | A fresh login could be invisible, giving 401s straight after logging in |
| Cookie host match `LIKE '%amazon.co.uk'` | Would also read cookies from look-alike domains and send them to Amazon |
| Discovered content host trusted blindly | Cookies would follow whatever host `/account/endpoint` named. Now allow-listed |
| File names not stripped of `/`, `\`, `..` | A crafted name could write outside the destination root |
| Deleted-in-Amazon files still in the cache | Were downloaded from the stale cache. Now flagged and skipped |
| Config typos and bad timezones ignored | Silently fell back to defaults. Now an error at load |

## 12. Backlog

Not planned; recorded so the decision is visible.

| Item | Status |
|---|---|
| Album membership export (CSV of album → file) | **Not wanted** (Dan, 2026-12-11). Was open question 3 |
| Scheduled incremental runs | Not needed yet; a PowerShell loop over `apltr sync` does it |
| `report`, `--json`, `--owner`, `--type`, log file, `models.csv` | Built only if a need appears |
| Re-filing videos downloaded to `_Unsorted` before 2026-12-11 | Not built: those files have already been moved into the Lightroom library |
