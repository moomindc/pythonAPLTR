# apltr — Amazon Photos → Lightroom Classic

This is very much a vibe-coded project to scratch my own itch.  That being I have 
all my photos automatically uploading and backing up to Amazon photos, directly 
from my iPhone (and so does the family) in addition getting photos off devices 
on Windows is not a great process with each photo needing to be processed as 
part of the download, and to compound it all the USB C port on my iPhone 15 is 
broken.  So born is apltr.

Downloads your Amazon Photos **originals** — full resolution, original container,
every EXIF field intact, Live Photos included — and files them by the device that
took them, ready for Lightroom Classic importation.  The by device allows me to 
separate the photos of my wife and I, until such a time as we have identical 
devices.

You will end up with something like below:-

```
D:/Photos/AmazonImport/
  iPhone15Pro/2026/2026-11-28/2026-11-28_19-14-10_644.heic
  iPhone15Pro/2026/2026-11-28/2026-11-28_19-14-10_644.MOV    <- Live Photo motion
  iPhone14/2026/2026-11-28/2026-11-28_12-14-17_690.jpeg
  iPhone14/2026/2026-11-28/2026-11-28_17-02-41_000.mov       <- standalone clip
  _Unsorted/2026/2026-11-28/...                              <- no camera model
```

The only thing that is different is that the file names are no longer the same as 
on the iPhone, this seems to happen on upload so there is no recourse to restore them.

This is working end to end, verified against a live UK account (I'm pretty sure it 
will work for other regions, but only `uk` and `us` are configured).

| check | result |
|---|---|
| Downloaded across four test windows | 70 files, **0 failures, 0 MD5 mismatches** |
| Compared against a years-old USB-imported folder | **32/32 byte-identical** |
| Re-download of the same window | identical hash set, 0 renamed, 0 relocated |
| Live Photo pairs split across folders | **0** |
| Tests | 123, no network required |

- `PRD.md` — what this is and why
- `SPEC.md` — technical specification
- `docs/PHASE0-FINDINGS.md` — what the live API actually does, with dates

## How it works

The top-level folder **is** the EXIF camera model. That is a transcription of
recorded metadata, not a guess, so a file cannot be misfiled, sorting by device 
sorts by person for free, and keeps working when either of you upgrades. An 
unrecognised camera simply gets its own folder.

**Files are never modified.** No EXIF rewriting, no XMP sidecars, no transcoding.
Ownership lives purely in the folder path. Every file is verified byte-for-byte
against the MD5 Amazon itself records.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\Activate.ps1          # so plain `apltr ...` works
```

Every example below uses `apltr`, which needs the venv activated. Without activating
it, `.\.venv\Scripts\python.exe -m apltr ...` does exactly the same thing.

Then **log in to Amazon Photos in Firefox**. That is the whole authentication step:
`apltr` reads the session straight from Firefox's `cookies.sqlite` on each run, so
there is no credential of its own to store, leak or expire. Nothing is written to a
keyring and no cookie value is ever logged or printed.

> Firefox specifically: Chrome 127+ encrypts cookies with App-Bound Encryption,
> which cannot be read this way.

Edit `apltr.yaml` — at minimum `destination.root`.  This is the real configuration 
file for the application. Unknown keys are rejected, so a typo fails loudly rather
than being ignored.

**Always run `apltr` from this folder.** Both `apltr.yaml` and the ledger
(`.apltr/state.db`, which remembers what has been scanned and downloaded) are looked
up in the *current directory*. Run it from somewhere else and you get built-in
defaults and an empty ledger — `apltr` warns when no `apltr.yaml` is found, and
`apltr doctor` prints the config and ledger paths in use. Nothing would be
overwritten (existing files are recognised by MD5), but history would be forgotten.

## Commands

```
apltr doctor                                 check auth, endpoints, destination, free space
apltr scan   --from DATE --to DATE           cache metadata for a window
apltr plan   --from DATE --to DATE           report: what, how big, whose. No download
apltr sync   --from DATE --to DATE           download
apltr verify --from DATE --to DATE           re-check on-disk files against Amazon's MD5
apltr gaps  [--from DATE --to DATE]          date ranges never scanned. No network
```

Dates are `YYYY-MM-DD` and **`--to` is inclusive** — `--to 2026-07-31` includes all
of 31 July. Every command takes `--config PATH`.

| flag | applies to | meaning |
|---|---|---|
| `--model NAME` | `plan`, `sync` | only that device folder, e.g. `--model iPhone14` |
| `--limit N` | `sync` | stop after N files — good for a first taste |
| `--workers N` | `sync` | parallel downloads (default from `apltr.yaml`) |
| `--dry-run` | `sync` | print destination paths, write nothing |
| `--no-rescan` | `sync` | trust the cache: only scan days never scanned before (faster, can miss late uploads) |
| `--from`, `--to` | `gaps` | optional; defaults to earliest cached day .. today |

## Examples

**Everything for July 2026**

```powershell
apltr sync --from 2026-07-01 --to 2026-07-31
```

**Look before you leap** — same window, nothing written:

```powershell
apltr plan    --from 2026-07-01 --to 2026-07-31    # counts and sizes by device
apltr sync    --from 2026-07-01 --to 2026-07-31 --dry-run    # exact paths
```

**One day**

```powershell
apltr sync --from 2026-07-04 --to 2026-07-04
```

**Just my wife's phone for a quarter**

```powershell
apltr sync --from 2026-07-01 --to 2026-09-30 --model iPhone14
```

**Try ten files first**, then let the rest follow:

```powershell
apltr sync --from 2026-07-01 --to 2026-07-31 --limit 10
apltr sync --from 2026-07-01 --to 2026-07-31          # picks up where it left off
```

**A whole year, month by month** — keeps each run small and resumable:

```powershell
1..12 | ForEach-Object {
    $m = $_.ToString('00')
    $last = [DateTime]::DaysInMonth(2026, $_)
    apltr sync --from "2026-$m-01" --to "2026-$m-$last"
    if ($LASTEXITCODE -ne 0) { "stopped at month $m (exit $LASTEXITCODE)"; break }
}
```

The `break` matters: on an expired session (exit `3`) there is no point carrying on,
and on a failure (exit `1`) you want to see it rather than scroll past it.

**Confirm what's on disk is intact** (no network, re-hashes every file):

```powershell
apltr verify --from 2026-07-01 --to 2026-07-31
```

**Typical first session**

```powershell
apltr doctor                                       # is the session good, is there room
apltr gaps                                         # any windows I never scanned
apltr plan  --from 2026-07-01 --to 2026-07-31      # how much am I about to pull
apltr sync  --from 2026-07-01 --to 2026-07-31      # pull it
apltr verify --from 2026-07-01 --to 2026-07-31     # prove it
```

**Find windows you never actually asked Amazon about**

```powershell
apltr gaps                                      # earliest cached day .. today
apltr gaps --from 2025-09-01 --to 2026-12-10    # a range you care about
```

Every `sync` first re-asks Amazon about its whole window (metadata only — one
request per 200 files), then downloads whatever is not already on disk. It is safe
to interrupt and re-run: it converges, skips what it already has, and transfers
nothing on a repeat run. Date ranges are the control for "don't re-download what I
already have in Lightroom" — the tool never opens your `.lrcat` catalog.

## Proving you have everything

The promise is: **after `sync --from A --to B` reports `Window complete`, every
photo and video Amazon holds for those days is on disk and MD5-verified.** This is
how each way of missing a file is closed off:

| how a file could be missed | what stops it |
|---|---|
| Amazon's paging returns fewer results than exist | Amazon reports a total `count`; if paging delivers fewer distinct files, or the total changes mid-scan, the scan **fails** and the window is not credited. Nothing is downloaded from a partial list |
| The phone uploads *after* you synced that window (common — ~20% of files reach Amazon a day or more after capture, ~11% a month or more) | `sync` re-scans the whole window every run, so **re-running a window always picks up late arrivals**. See below |
| Timezones: a photo taken at 23:30 local is "tomorrow" in UTC | Amazon is queried a day wider each side than you asked, then filtered by *local* capture date. Measured over 11,096 files: none was more than 14 h from Amazon's date. Any file beyond the padding is reported by name |
| A download fails, is cut short, or has a bad MD5 | Never marked done. The run exits `1`, and re-running the same command retries it |
| Session expires mid-run | The run stops cleanly with exit `3`; log in to Amazon in Firefox again and re-run |
| Amazon lists a file without an MD5/size, or a Live Photo whose motion half is advertised but not listed | Reported as a yellow warning on every scan — never silently dropped |
| You never asked about some days | `apltr gaps` lists them |

### Late uploads: re-run recent windows

A scan can only see what Amazon has *at that moment*. If Dawn's phone uploads a
week's backlog on Friday, Monday's sync of that week never saw it. Because `sync`
re-scans by default, the fix is simply to **overlap your windows** — e.g. always
start a month before your last run:

```powershell
apltr sync --from 2026-11-01 --to 2026-12-11    # Nov was done last time; costs ~0 bytes
```

Already-downloaded files cost one metadata lookup and no transfer.
`--no-rescan` skips the re-scan for days already scanned (faster, but blind to late
uploads).

### `apltr verify` — integrity *and* completeness

```powershell
apltr verify --from 2026-07-01 --to 2026-07-31
```

Re-hashes every downloaded file in the window against Amazon's MD5, **and** lists any
file in the cache for that window that has never reached the disk, plus any days that
were never scanned. Exit code `0` means all three are clean. It works from the cache
(no network), so it is only as current as the last scan — run `sync` first if
uploads may have arrived since.

### `apltr gaps` — days you never asked about

`apltr gaps` answers *"are there days I've never looked at?"* It reads the run history
in `.apltr/state.db` and reports every date range with no successful `scan` behind it.
No network, instant, safe to run any time.

```
apltr gaps --from 2025-09-01 --to 2026-12-10
2025-09-01 .. 2026-12-10 fully scanned.
```

With `--from`/`--to` omitted it reports from the earliest day in the cache to today,
and says so — anything older than that has never been scanned either. `apltr doctor`
reports the library's true extent, so you can see how far back there is to go.

**Coverage is tracked by run history, not by what's in the cache**, and that
distinction matters. Files are filed by their EXIF capture date, but Amazon is queried
by UTC `contentDate`. A handful of files can therefore turn up in a month you never
scanned, pulled in by a neighbouring window — so "the cache has files from January"
is *not* evidence that January was ever enumerated. Only a `scan` run that completed
successfully counts. "Fully scanned" means *scanned at some point*, not *scanned since
the last upload* — see late uploads above.

### Deleted in Amazon

If you delete or trash something in Amazon (the receipts and screenshots) before
syncing, the next scan of that window notices it is gone and it is **not**
downloaded, even if an earlier scan had cached it. Files already on disk are never
touched. If it is restored from Amazon's trash, the next scan picks it up again.

### Known blind spots

- A few very old files (2021-era camcorder imports, in my library) have no
  `contentDate` at all. No date-windowed scan can ever see them, so `gaps` will
  report their range as covered while they stay invisible.
- Live Photo motion that Amazon never received (e.g. Dawn's phone from October
  2026, see `docs/PHASE0-FINDINGS.md` F-9) cannot be downloaded — there is nothing
  to download. The still arrives on its own.

## Importing into Lightroom Classic

**File → Import Photos and Video** (`Ctrl+Shift+I`)

1. **Source** (left panel): pick the folder — root, one device, one year, or one date
   folder. Tick **Include Subfolders**.
2. **Top centre: click `Add`.** The four options are Copy as DNG / Copy / Move / Add.
3. Watch the **Destination panel on the right vanish.** That's your guarantee — under
   `Add` there is no destination to get wrong. Lightroom indexes the files where they
   sit.
4. **File Handling** (right): tick **Don't Import Suspected Duplicates** so re-imports
   are safe. Previews **Minimal** or **Embedded & Sidecar** is fastest.
5. **Import.**

Lightroom mirrors the on-disk tree in its Folders panel, so the top level doubles as
a per-phone view. The `_apltr/` manifest folder is ignored automatically — it holds
only CSVs.

### Why `Add` and not `Copy`

This is a correctness requirement, not a preference. There are two independent
reasons, and either one on its own is sufficient.

**1. Lightroom cannot organise by camera model.** Its only `Organize` options are
*Into one folder* and *By date*. There is no "by camera" — so Copy would flatten
`iPhone15Pro/` and `iPhone14/` into a single date tree and **discard the device
split**, which is the entire purpose of this tool. The structure cannot be recreated
afterwards from inside Lightroom.

**2. Copy re-derives every folder from Lightroom's own reading of the file**, and for
`.MOV` files that reading is genuinely unreliable. Each clip carries *two* timestamps:

```
com.apple.quicktime.creationdate = 2026-01-29T19:32:43-0700   local time, with offset
moov/mvhd creation_time          = 2026-01-30 02:32:43 UTC    the same instant in UTC
```

Both are correct; they describe one moment. But a reader that picks `mvhd` and treats
it as local time files a 19:32 capture on the **next day** — and Lightroom Classic's
video timezone handling has historically been inconsistent between versions.

This is not hypothetical. The previous USB-based workflow did exactly that, and the
proof is in the existing library: **three Live Photo pairs are split across two day
folders**, the still on one day and its motion clip on the next.

```
2026-01-29/IMG_0736.HEIC     2026-01-30/IMG_0736.MOV     <- one Live Photo, two days
2026-01-29/IMG_0741.HEIC     2026-01-30/IMG_0741.MOV
2026-01-28/IMG_0732.HEIC     2026-01-29/IMG_0732.MOV
```

`apltr` cannot do this, because a motion file is a **child asset** of its still in
Amazon's data model and inherits its timestamp rather than resolving its own. Pairs
stay together by construction — 0 split pairs across every test window.

**So under `Add`:** the folders are ours, already verified byte-for-byte, and
Lightroom has no say in them. It also means no second copy of your library on disk.

**Residual, and cosmetic:** Lightroom may still *display* a shifted capture time for
some clips. That affects sort order within a day and date-based smart collections —
but not which folder the file is in, which is the thing that's hard to undo.

**HEIC:** Lightroom Classic 15 reads HEIF/HEIC natively — no Microsoft Store
extensions needed. (Older versions on Windows do require the HEIF Image Extensions
and HEVC Video Extensions.)

**Live Photos:** Lightroom Classic has no concept of one. It imports the `.heic` and
the `.MOV` as two unrelated items and no setting changes that. Two layouts are
supported:

```yaml
lightroom:
  motion_subfolder: ""          # default: motion sits beside its still
  motion_subfolder: "_Motion"   # motion one level deeper, so importing the
                                # date folder picks up stills only
```

Either way the files stay on disk and remain MD5-verifiable. Side by side preserves
the Live Photo capability for Apple Photos, Immich and future tools.

## Dates and timezones

A photo belongs in the folder for the day **you experienced**, not the UTC day. That
is harder than it sounds, and getting it right is most of what this tool does.

- **Stills** carry `dateTimeOriginal`, which is already local wall-clock. Amazon
  formats it with a trailing `Z`, but that `Z` is a lie and is deliberately ignored.
  This covers ~98% of files.
- **Live Photo motion** files inherit their still's timestamp exactly, because they
  are child assets of it in Amazon's data model. A pair therefore **cannot** split
  across two day folders.
- **Standalone videos** have no `dateTimeOriginal`. Amazon's `contentDate` is local
  for them (while being genuine UTC for photos — same field, two meanings), so it is
  taken as-is.
- **GPS** supplies the timezone on the remaining fallback paths, where only a UTC
  instant exists. Roughly half of all files carry ISO 6709 coordinates.

Every resolution records its source, so any file's date is auditable in the manifest:
`dateTimeOriginal`, `dateTimeOriginal(from parent)`, `contentDate(video-local)`,
`contentDate+gps`, `createdDate(weak_date)`, and so on.

Amazon's own filename is **not** a usable time source and is treated purely as a
name: for photos it is UTC, for videos sometimes UTC, sometimes local, and sometimes
`creationDate + 1h`.

See [Why `Add` and not `Copy`](#why-add-and-not-copy) for what this means at import
time.

## Things worth knowing

- **Standalone videos are filed by the model inside the file.** Amazon's video
  metadata has no `make`/`model` at all, but the clip itself records it
  (`com.apple.quicktime.model = "iPhone 15 Pro"`). So each such clip is downloaded
  to `_apltr/staging/`, verified, read, and moved into the same model folder as that
  phone's photos. `plan` and `--dry-run` show these clips under `_Unsorted`, because the
  model isn't known until the bytes arrive. Clips with no model inside (edited exports,
  WhatsApp saves, screen recordings) stay in `_Unsorted`; the reason per file is in
  `_Unsorted/_why.csv`. Live Photo motion files inherit their still's folder as before.
  The file is only read, never changed.
- **Amazon renames your uploads.** Stored names are capture timestamps like
  `2026-11-28_19-14-10_644.heic`; the original `IMG_nnnn` is not preserved by Amazon
  and cannot be recovered. Amazon's filename is also unreliable as a *time* source —
  for photos it is UTC, for videos sometimes UTC and sometimes local.
- **`.qt` → `.MOV`.** Amazon labels QuickTime as `qt`. The bytes are genuine
  QuickTime (`ftypqt`), but Windows and Lightroom don't recognise the extension, so
  we write `.MOV`. This is the only deviation from Amazon's stored name, it alters no
  bytes, and it's recorded in the manifest.
- **Attribution answers "which phone took this"**, not "whose photo is it". An
  AirDropped photo keeps the originating device's model — which is exactly what a
  model-named folder claims to mean.
- **Every run writes a manifest** to `<root>/_apltr/manifests/<run_id>.csv` with the
  node id, path, device, owner, filing reason, date source, MD5s and outcome per file.

## Reality check

This uses Amazon's **undocumented internal** Drive v1 API, the one the Photos web app
itself calls. There is no public Amazon Photos API. Amazon can change or remove these
endpoints without notice; all such knowledge is confined to `apltr/api/client.py` so
a breakage is one file to fix, and `apltr doctor` detects it early.

The tool is **read-only** against Amazon — no uploads, edits, moves or deletions.
That's enforced by a test asserting `api/client.py` contains no mutating HTTP verb.
Locally it never overwrites a file and deletes only its own `.part` files.

Amazon's Conditions of Use discourage automated access. This is personal use of your
own data, at a low request rate, with no circumvention of rate limits — a deliberate
decision, worth making consciously.

## Exit codes

| code | meaning |
|---|---|
| `0` | success (for `sync`: everything attempted succeeded) |
| `1` | some files failed or are missing — details on screen and in the manifest; re-run |
| `2` | bad arguments or configuration |
| `3` | Amazon session expired — log in again in Firefox, re-run |
| `4` | destination unusable (cloud-sync folder, not enough space, cannot create) |
| `5` | Amazon's API returned something unexpected, **or a scan came back incomplete** — nothing was downloaded from it; re-run, and if it persists the API has changed |
| `130` | cancelled with Ctrl+C — in-flight files finish, the rest are left for the next run |

## Security

- **Your Amazon session never leaves your machine except to Amazon.** Cookies are
  read from Firefox's `cookies.sqlite` on each run (via a temporary copy that is
  deleted immediately), held in memory, and sent only over HTTPS to Amazon-owned
  hosts — the download host Amazon advertises is checked against an allow-list
  before any cookie is sent to it. Cookie values are never printed, logged or
  written anywhere. Only cookies for `amazon.co.uk` (or `amazon.com`) and its
  subdomains are read.
- **Read-only against Amazon** — enforced by a test (see Reality check).
- **Nothing outside the destination is written.** File names come from Amazon and
  are sanitised: path separators, `..`, Windows-forbidden characters and device
  names (`NUL`, `COM1`…) are neutralised, and every path is checked to sit under
  `destination.root`.
- **Never overwrites.** A different file already at a path gets ` (apltr-2)`; a file
  that appears mid-download is left alone and the download is reported failed.
- `.apltr/state.db` contains your library's metadata (file names, dates, GPS
  coordinates, camera models). It is git-ignored; don't publish it.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q      # 123 tests, no network required
```
