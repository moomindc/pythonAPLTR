"""apltr -- Amazon Photos to Lightroom Classic. CLI surface."""
from __future__ import annotations
import sys

# Windows consoles default to cp1252, which cannot encode rich's spinner glyphs.
# Must happen before Console() is constructed.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import sqlite3
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.progress import (BarColumn, Progress, SpinnerColumn, TaskProgressColumn,
                           TextColumn, TimeRemainingColumn)
from rich.table import Table

from .api.client import AmazonPhotos, ApiBreakage
from .auth.cookies import AuthError, read_firefox
from .auth.session import SessionExpired, build_client
from .config import Config
from .download.fetcher import RateLimiter, fetch_one
from .download.layout import PathClaims, dest_path, resolve_collision
from .filing.device import file_from_video
from .index.scanner import scan as run_scan
from .index.store import Store
from .report.manifest import Manifest, write_unsorted_report
from .util.hashing import md5_file
from .util.paths import free_bytes, is_synced
from .util.qtmeta import video_model

app = typer.Typer(add_completion=False, no_args_is_help=True,
                  help="Download Amazon Photos originals, filed by capture device.")
con = Console()

# The ledger lives in the CURRENT directory, like ./apltr.yaml. Always run apltr
# from the same folder: a different folder means a fresh, empty ledger (no files
# are lost or overwritten -- existing ones are recognised by MD5 -- but history,
# `gaps` and anything you moved out of the destination are forgotten).
STATE = Path(".apltr/state.db")


def _open_store() -> Store:
    """Open the ledger and surface anything a schema migration changed."""
    store = Store(STATE)
    for note in store.notes:
        con.print(f"[dim]{note}[/]")
    return store


# ------------------------------------------------------------------ helpers

def _cfg(config: Optional[Path]) -> Config:
    try:
        cfg = Config.load(config)
    except Exception as exc:
        con.print(f"[red]Config error:[/] {exc}")
        raise typer.Exit(2)
    if cfg.source is None:
        con.print("[yellow]No apltr.yaml in this folder -- using built-in defaults "
                  f"(destination {cfg.destination.root}). Run apltr from the "
                  "folder holding apltr.yaml, or pass --config.[/]")
    return cfg


def _api(cfg: Config) -> AmazonPhotos:
    try:
        jar = read_firefox(cfg.region)
    except AuthError as exc:
        con.print(f"[red]Auth:[/] {exc}")
        raise typer.Exit(3)
    missing = jar.missing(cfg.region)
    if missing:
        con.print(f"[yellow]Warning:[/] missing auth cookies: {', '.join(missing)}")
    return AmazonPhotos(build_client(jar, cfg.region))


def _dates(frm: str, to: str) -> tuple[date, date]:
    try:
        a = date.fromisoformat(frm)
        b = date.fromisoformat(to)
    except ValueError:
        con.print("[red]Dates must be YYYY-MM-DD[/]")
        raise typer.Exit(2)
    if b < a:
        con.print("[red]--to is before --from[/]")
        raise typer.Exit(2)
    return a, b + timedelta(days=1)       # --to is inclusive


def _guard_destination(cfg: Config, need_bytes: int = 0, create: bool = True) -> None:
    root = cfg.destination.root
    if (marker := is_synced(root)) and not cfg.destination.allow_synced_destination:
        con.print(f"[red]Destination is inside a cloud-sync folder ({marker}):[/] {root}")
        con.print("Set destination.allow_synced_destination: true to override.")
        raise typer.Exit(4)
    if create:
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            con.print(f"[red]Cannot create destination {root}:[/] {exc}")
            raise typer.Exit(4)
    if need_bytes:
        free = free_bytes(root)
        if free < need_bytes * 1.1:
            con.print(f"[red]Not enough space:[/] need ~{need_bytes/2**30:.1f} GiB "
                      f"+10%, have {free/2**30:.1f} GiB free on {root}")
            raise typer.Exit(4)


# ------------------------------------------------------------------ commands

@app.command()
def doctor(config: Optional[Path] = typer.Option(None, "--config")):
    """Check credentials, endpoints, destination and free space."""
    cfg = _cfg(config)
    t = Table("check", "result", show_lines=False)

    try:
        jar = read_firefox(cfg.region)
        missing = jar.missing(cfg.region)
        t.add_row("Firefox cookies", f"[green]{len(jar.cookies)} from {jar.source}[/]")
        t.add_row("auth cookies", "[green]all present[/]" if not missing
                  else f"[red]missing: {', '.join(missing)}[/]")
    except AuthError as exc:
        t.add_row("Firefox cookies", f"[red]{exc}[/]")
        con.print(t)
        raise typer.Exit(3)

    api = AmazonPhotos(build_client(jar, cfg.region))
    try:
        api.usage()
        t.add_row("API auth", "[green]OK (cookies + x-amz-clouddrive-appid)[/]")
    except SessionExpired as exc:
        t.add_row("API auth", f"[red]{exc}[/]")
    except Exception as exc:
        t.add_row("API auth", f"[red]{type(exc).__name__}: {exc}[/]")

    try:
        t.add_row("content host", f"[green]{api.content_base()}[/]")
    except Exception as exc:
        t.add_row("content host", f"[yellow]{exc}[/]")

    root = cfg.destination.root
    marker = is_synced(root)
    t.add_row("destination", f"{root}" + (f"  [red](inside {marker}!)[/]" if marker else ""))
    try:
        t.add_row("free space", f"{free_bytes(root)/2**30:.1f} GiB")
    except Exception as exc:
        t.add_row("free space", f"[red]{exc}[/]")
    t.add_row("date folders", datetime.now().strftime(cfg.destination.date_folder_format))
    t.add_row("config file", str(cfg.source) if cfg.source
              else "[yellow](none found -- built-in defaults)[/]")
    t.add_row("ledger", str(STATE.resolve()) + ("" if STATE.exists()
                                                 else "  [yellow](new)[/]"))
    t.add_row("owner map", ", ".join(cfg.models.owners) or "[dim](none - reporting only)[/]")
    con.print(t)


@app.command()
def scan(from_: str = typer.Option(..., "--from"), to: str = typer.Option(..., "--to"),
         config: Optional[Path] = typer.Option(None, "--config")):
    """Fetch metadata for a date range into the local cache."""
    cfg = _cfg(config)
    start, end = _dates(from_, to)
    api, store = _api(cfg), _open_store()
    rid = store.start_run("scan", from_, to)
    try:
        with Progress(SpinnerColumn(), TextColumn("{task.description}"),
                      console=con) as p:
            task = p.add_task("scanning...", total=None)
            def tick(s):
                p.update(task, description=f"scanned {s.files} files, "
                                           f"{s.live_assets} Live Photo videos")
            stats = run_scan(api, store, cfg, start, end, progress=tick)
        con.print(f"[green]{stats.files}[/] files + [green]{stats.live_assets}[/] "
                  f"Live Photo motion components cached"
                  + (f", {stats.skipped_no_md5} skipped (no md5/size)"
                     if stats.skipped_no_md5 else ""))
        _scan_warnings(stats)
        if stats.models:
            t = Table("folder", "files")
            for k, v in sorted(stats.models.items(), key=lambda kv: -kv[1]):
                t.add_row(k, str(v))
            con.print(t)
        store.finish_run(rid, "ok", stats.files + stats.live_assets, 0, 0, 0)
    except SessionExpired as exc:
        store.finish_run(rid, "auth", 0, 0, 0, 0)
        con.print(f"[red]{exc}[/]")
        raise typer.Exit(3)
    except ApiBreakage as exc:
        store.finish_run(rid, "api_breakage", 0, 0, 0, 0)
        con.print(f"[red]API contract changed:[/] {exc}")
        raise typer.Exit(5)
    finally:
        store.close()


def _attributable(r) -> bool:
    """A video Amazon could not file: its folder comes from the file (PRD Q9)."""
    return r["media_kind"] == "video" and not r["model_folder"]


def _scan_warnings(stats) -> None:
    """Anything a scan saw but could not turn into a downloadable file. Never silent."""
    if stats.amazon_count is None:
        con.print("[yellow]  Amazon reported no total for this query, so the scan "
                  "could not be checked for completeness.[/]")
    else:
        con.print(f"[dim]  complete: all {stats.amazon_count} results Amazon "
                  "reported were received[/]")
    if stats.skipped_no_md5:
        con.print(f"[yellow]  {stats.skipped_no_md5} file(s) skipped: Amazon lists "
                  "them without an MD5/size, so they cannot be downloaded or "
                  "verified (usually still processing an upload -- retry later).[/]")
    if stats.live_missing:
        con.print(f"[yellow]  {stats.live_missing} Live Photo still(s) advertise a "
                  "motion file that Amazon did not list -- the still is downloaded, "
                  "the motion half cannot be.[/]")
    if stats.drifted:
        con.print(f"[yellow]  {len(stats.drifted)} file(s) have a capture date more "
                  "than a day from Amazon's contentDate; scan their capture dates "
                  "too, or they can be missed:[/]")
        for d in stats.drifted[:10]:
            con.print(f"[yellow]    {d}[/]")
    if stats.gone:
        con.print(f"[dim]  {stats.gone} cached file(s) no longer in Amazon "
                  "(deleted/trashed) -- will not be downloaded[/]")


def _scan_window(api, store: Store, cfg: Config, frm: str, to: str) -> None:
    """Scan one window and record it, so coverage is credited only on success."""
    start, end = _dates(frm, to)
    rid = store.start_run("scan", frm, to)
    try:
        stats = run_scan(api, store, cfg, start, end)
    except SessionExpired:
        store.finish_run(rid, "auth", 0, 0, 0, 0)
        raise
    except ApiBreakage:
        store.finish_run(rid, "api_breakage", 0, 0, 0, 0)
        raise
    except BaseException:
        store.finish_run(rid, "error", 0, 0, 0, 0)
        raise
    store.finish_run(rid, "ok", stats.files + stats.live_assets, 0, 0, 0)
    con.print(f"[dim]  {frm}..{to}: {stats.files} files + {stats.live_assets} "
              f"Live Photo components found in Amazon[/]")
    _scan_warnings(stats)


@app.command()
def gaps(from_: Optional[str] = typer.Option(None, "--from"),
         to: Optional[str] = typer.Option(None, "--to"),
         config: Optional[Path] = typer.Option(None, "--config")):
    """Date ranges that have never been scanned. No network."""
    _cfg(config)
    store = _open_store()
    try:
        lo = from_ or store.earliest_cached_day()
        if not lo:
            con.print("[yellow]Nothing cached yet -- scan a range first.[/]")
            raise typer.Exit(0)
        hi = to or date.today().isoformat()
        _dates(lo, hi)
        holes = store.scan_gaps(lo, hi)
        if not holes:
            con.print(f"[green]{lo} .. {hi} fully scanned.[/]")
            raise typer.Exit(0)
        t = Table("never scanned", "days", "files currently cached from it")
        for a, b in holes:
            n = len(store.nodes_between(a, b))
            d = (date.fromisoformat(b) - date.fromisoformat(a)).days + 1
            t.add_row(f"{a} .. {b}", str(d), str(n))
        con.print(t)
        con.print("[dim]Cached files inside a never-scanned range arrived via "
                  "EXIF dates from other scans; the range itself is unverified.[/]")
        if not from_:
            con.print(f"[yellow]Note:[/] this report starts at {lo}, the earliest "
                      "date in the cache. Anything older has never been scanned "
                      "either -- pass --from to look further back, and see "
                      "`apltr doctor` for the library's true extent.")
        con.print(f"Fill them: [bold]apltr sync --from {holes[0][0]} "
                  f"--to {holes[0][1]}[/]")
    finally:
        store.close()


@app.command()
def plan(from_: str = typer.Option(..., "--from"), to: str = typer.Option(..., "--to"),
         model: Optional[str] = typer.Option(None, "--model"),
         config: Optional[Path] = typer.Option(None, "--config")):
    """Dry run: what would be downloaded, by device and date. No network if cached."""
    cfg = _cfg(config)
    _dates(from_, to)
    store = _open_store()
    try:
        rows = store.nodes_between(from_, to)
        if holes := store.scan_gaps(from_, to):
            con.print("[yellow]Not fully scanned[/] -- these counts are incomplete: "
                      + ", ".join(f"{a}..{b}" for a, b in holes))
            con.print("[dim]`apltr sync` for this range will scan them first.[/]")
        if model:
            rows = [r for r in rows if (r["model_folder"] or "") == model]
        if not rows:
            con.print("[yellow]Nothing cached for that range.[/] Run `apltr scan` first.")
            raise typer.Exit(0)

        done = store.settled_ids()
        by: dict[tuple[str, str], list] = {}
        for r in rows:
            key = (r["model_folder"] or cfg.destination.unsorted_folder,
                   r["owner"] or "-")
            by.setdefault(key, []).append(r)

        t = Table("device folder", "owner", "files", "of which Live video",
                  "size", "already have")
        tot = n = 0
        for (folder, owner), rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
            size = sum(r["size"] for r in rs)
            live = sum(1 for r in rs if r["asset_type"] == "LIVE_VIDEO")
            have = sum(1 for r in rs if r["node_id"] in done)
            t.add_row(folder, owner, str(len(rs)), str(live),
                      f"{size/2**20:.1f} MiB", str(have))
            tot += size
            n += len(rs)
        con.print(t)
        con.print(f"Total: [bold]{n}[/] files, [bold]{tot/2**20:.1f} MiB[/] "
                  f"({tot/2**30:.2f} GiB)   destination: {cfg.destination.root}")

        reasons: dict[str, int] = {}
        for r in rows:
            if not r["model_folder"]:
                reasons[r["filing_reason"]] = reasons.get(r["filing_reason"], 0) + 1
        if reasons:
            con.print(f"[yellow]_Unsorted:[/] {reasons}")
        pending_videos = sum(1 for r in rows if not r["model_folder"]
                             and r["media_kind"] == "video"
                             and r["node_id"] not in done)
        if pending_videos:
            con.print(f"[dim]{pending_videos} of those are videos: Amazon records no "
                      "model for video, so each is filed by the model inside the "
                      "file once downloaded. Clips with none stay in _Unsorted.[/]")
    finally:
        store.close()


@app.command()
def sync(from_: str = typer.Option(..., "--from"), to: str = typer.Option(..., "--to"),
         model: Optional[str] = typer.Option(None, "--model"),
         limit: Optional[int] = typer.Option(None, "--limit"),
         workers: Optional[int] = typer.Option(None, "--workers"),
         dry_run: bool = typer.Option(False, "--dry-run"),
         rescan: bool = typer.Option(
             True, "--rescan/--no-rescan",
             help="re-ask Amazon about the whole window first (default). "
                  "--no-rescan trusts the cache and scans only never-scanned days."),
         config: Optional[Path] = typer.Option(None, "--config")):
    """Download originals for a date range, filed by capture device."""
    cfg = _cfg(config)
    start, end = _dates(from_, to)
    if workers is not None and workers < 1:
        con.print("[red]--workers must be at least 1[/]")
        raise typer.Exit(2)
    store = _open_store()
    api = _api(cfg)

    # By default the WHOLE window is re-enumerated on every run. Phones upload
    # late -- measured 2026-12-11, ~20% of files reached Amazon more than a day
    # after capture and ~11% more than a month after -- so an earlier scan of a
    # window says nothing about what has arrived since. Re-scanning is metadata
    # only (one request per 200 files) and is what makes "re-run the window" a
    # complete answer. --no-rescan restores the old cache-trusting behaviour.
    todo_scans = [(from_, to)] if rescan else store.scan_gaps(from_, to)
    if todo_scans:
        why = "checking Amazon" if rescan else "never scanned"
        con.print("[dim]" + ", ".join(f"{a}..{b}" for a, b in todo_scans)
                  + f" ({why}) ...[/]")
        try:
            for a, b in todo_scans:
                _scan_window(api, store, cfg, a, b)
        except SessionExpired as exc:
            con.print(f"[red]{exc}[/]")
            store.close()
            raise typer.Exit(3)
        except ApiBreakage as exc:
            con.print(f"[red]Scan incomplete -- nothing downloaded:[/] {exc}")
            store.close()
            raise typer.Exit(5)

    rows = store.nodes_between(from_, to)
    if model:
        rows = [r for r in rows if (r["model_folder"] or "") == model]
    done = store.settled_ids()
    todo = [r for r in rows if r["node_id"] not in done]
    if limit:
        todo = todo[:limit]

    if not todo:
        con.print(f"[green]Nothing to do[/] -- all {len(rows)} files already downloaded.")
        store.close()
        return

    need = sum(r["size"] for r in todo)
    _guard_destination(cfg, need, create=not dry_run)
    con.print(f"{len(todo)} files, {need/2**20:.1f} MiB -> {cfg.destination.root}")

    if dry_run:
        for r in todo[:50]:
            cap = datetime.fromisoformat(r["capture_local"])
            later = (" [dim](device folder read from the file on download)[/]"
                     if _attributable(r) else "")
            con.print(f"  {dest_path(cfg, r['model_folder'], cap, r['name'], is_motion=r['asset_type'] == 'LIVE_VIDEO')}{later}")
        if len(todo) > 50:
            con.print(f"  ... and {len(todo) - 50} more")
        con.print(f"[dim](dry run; {len(todo)} files total, nothing downloaded)[/]")
        store.close()
        return

    rid = store.start_run("sync", from_, to)
    man = Manifest(cfg.destination.root / "_apltr/manifests" / f"{rid}.csv")
    limiter = RateLimiter(cfg.transfer.requests_per_second)
    nw = workers or cfg.transfer.max_workers
    claims = PathClaims()
    ok = failed = skipped = dup = 0
    nbytes = 0
    outcome = "ok"
    exit_code = 0

    def work(r):
        try:
            cap = datetime.fromisoformat(r["capture_local"])
            target = dest_path(cfg, r["model_folder"], cap, r["name"],
                               is_motion=r["asset_type"] == "LIVE_VIDEO")
            path, action = resolve_collision(target, r["md5"], r["size"], md5_file,
                                             claims=claims, node_id=r["node_id"])
            if action == "duplicate":
                twin = claims.owner(path) or "?"
                return r, "duplicate", path, 0, r["md5"], f"same bytes as node {twin}"
            if action == "skip":
                return r, "skipped", path, 0, r["md5"], None, None
            relocate = staging = None
            if _attributable(r):
                # PRD Q9: Amazon has no model for video, but the file does. Read it
                # from the verified bytes, then file the clip by it.
                staging = cfg.destination.root / "_apltr" / "staging"

                def relocate(part, r=r, cap=cap, fallback=path):
                    fm = video_model(part)
                    f = file_from_video(fm, cfg.models.aliases, cfg.models.owner_of)
                    if f is None:
                        return fallback, "write", fm      # stays in _Unsorted
                    new = dest_path(cfg, f.model_folder, cap, r["name"],
                                    is_motion=r["asset_type"] == "LIVE_VIDEO")
                    p2, act = resolve_collision(new, r["md5"], r["size"], md5_file,
                                                claims=claims, node_id=r["node_id"])
                    return p2, act, fm
            res = fetch_one(api, r["node_id"], r["owner_id"], path, r["md5"], r["size"],
                            chunk=cfg.transfer.chunk_size_bytes,
                            verify=cfg.transfer.verify_md5, limiter=limiter,
                            set_mtime=cap, relocate=relocate, staging=staging)
            return r, res.status, res.path, res.nbytes, res.md5, res.error, res.file_model
        except SessionExpired:
            raise
        except Exception as exc:
            # One bad file (unwritable folder, odd name...) must not sink the run.
            # Recorded as failed, so the next run retries it.
            return r, "failed", None, 0, None, f"{type(exc).__name__}: {exc}", None

    def record(r, status, path, got, digest, err, file_model):
        nonlocal ok, failed, skipped, dup, nbytes
        model_cols = {k: r[k] for k in ("camera_model", "model_folder", "owner",
                                        "filing_reason")}
        if file_model:
            f = file_from_video(file_model, cfg.models.aliases, cfg.models.owner_of)
            store.set_file_model(r["node_id"], file_model,
                                 f.model_folder if f else None, f.owner if f else None)
            if f:
                model_cols = {"camera_model": file_model, "model_folder": f.model_folder,
                              "owner": f.owner, "filing_reason": f.reason}
        if status == "skipped" and path is not None:
            twin = store.path_owner(str(path), r["node_id"])
            if twin:
                status = "duplicate"
                err = f"bytes already filed under node {twin}"
        lp = str(path) if path is not None else ""
        if path is not None:
            try:
                store.mark(r["node_id"], lp, status, nbytes=got,
                           md5_actual=digest, error=err)
            except sqlite3.IntegrityError as exc:
                # Another node already owns this file in the ledger. Record the
                # twin and carry on -- one row must not kill the run.
                status, err = "duplicate", f"ledger conflict: {exc}"
                try:
                    store.mark(r["node_id"], lp, status, nbytes=got,
                               md5_actual=digest, error=err)
                except sqlite3.IntegrityError as exc2:
                    con.print(f"[yellow]ledger[/] {r['name']}: {exc2}")
        man.add(node_id=r["node_id"], name=r["name"], local_path=lp,
                **model_cols,
                media_kind=r["media_kind"], asset_type=r["asset_type"],
                capture_local=r["capture_local"],
                capture_source=r["capture_source"],
                content_date_utc=r["content_date_utc"], size=r["size"],
                md5_expected=r["md5"], md5_actual=digest,
                parent_node_id=r["parent_node_id"], status=status, error=err)
        if status == "complete":
            ok += 1
            nbytes += got
        elif status == "skipped":
            skipped += 1
        elif status == "duplicate":
            dup += 1
        else:
            failed += 1
            con.print(f"[red]{status}[/] {r['name']}: {err}")

    pool = ThreadPoolExecutor(max_workers=nw)
    try:
        with Progress(SpinnerColumn(), TextColumn("{task.description}"), BarColumn(),
                      TaskProgressColumn(), TimeRemainingColumn(), console=con) as p:
            task = p.add_task("downloading", total=len(todo))
            pending = {pool.submit(work, r) for r in todo}
            # wait() with a timeout, not as_completed(): keeps the main thread
            # responsive to Ctrl+C on Windows.
            while pending:
                finished, pending = wait(pending, timeout=0.5,
                                         return_when=FIRST_COMPLETED)
                for fut in finished:
                    try:
                        record(*fut.result())
                    except SessionExpired as exc:
                        if outcome != "session_expired":
                            con.print(f"\n[red]{exc}[/]")
                        outcome, exit_code = "session_expired", 3
                        continue
                    p.update(task, advance=1,
                             description=f"ok={ok} skip={skipped} dup={dup} "
                                         f"fail={failed}")
                if outcome == "session_expired":
                    # Stop queued work; record what in-flight workers finish.
                    for f in pending:
                        f.cancel()
                    pending = {f for f in pending if not f.cancelled()}
        pool.shutdown(wait=True)
    except KeyboardInterrupt:
        outcome, exit_code = "cancelled", 130
        con.print("\n[yellow]Cancelled -- finishing in-flight files; queued files "
                  "are left for the next run.[/]")
        pool.shutdown(wait=True, cancel_futures=True)
    except BaseException:
        outcome = "error"
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    finally:
        man.close()
        # Re-read: clips filed by their file's model have left _Unsorted.
        unsorted = [r for r in store.nodes_between(from_, to)
                    if not r["model_folder"]]
        if unsorted:
            up = cfg.destination.root / cfg.destination.unsorted_folder / "_why.csv"
            write_unsorted_report(up, unsorted)
        if outcome == "ok" and failed:
            outcome, exit_code = "partial", 1
        store.finish_run(rid, outcome, ok, failed, skipped + dup, nbytes)
        remaining = store.unsettled_between(from_, to)
        store.close()

    if model:
        remaining = [r for r in remaining if (r["model_folder"] or "") == model]
    con.print(f"\n[bold]{ok}[/] downloaded, [bold]{skipped}[/] already present, "
              f"[{'red' if failed else 'green'}]{failed}[/] failed  "
              f"({nbytes/2**20:.1f} MiB)")
    if dup:
        con.print(f"[dim]{dup} duplicate Amazon id(s) point at a file already "
                  f"filed under another id -- nothing to download[/]")
    if remaining:
        con.print(f"[yellow]{len(remaining)} file(s) in {from_}..{to} are still not "
                  "on disk[/] -- re-run the same command to fetch them"
                  + (" (--limit was used)" if limit else "") + ".")
    else:
        con.print(f"[green]Window complete:[/] every file Amazon holds for "
                  f"{from_}..{to}" + (f" ({model})" if model else "")
                  + " is on disk"
                  + (", MD5-verified." if cfg.transfer.verify_md5 else
                     " (size-checked only: transfer.verify_md5 is off)."))
    con.print(f"manifest: {man.path}")
    if exit_code:
        raise typer.Exit(exit_code)


@app.command()
def verify(from_: str = typer.Option(..., "--from"), to: str = typer.Option(..., "--to"),
           config: Optional[Path] = typer.Option(None, "--config")):
    """Re-check on-disk files against Amazon's recorded MD5."""
    _cfg(config)
    _dates(from_, to)
    store = _open_store()
    try:
        # include_gone: a file deleted from Amazon since download is still on disk
        # and still checkable against the MD5 recorded when it was fetched.
        rows = store.nodes_between(from_, to, include_gone=True)
        ok = bad = missing = 0
        with Progress(SpinnerColumn(), TextColumn("{task.description}"), BarColumn(),
                      console=con) as p:
            task = p.add_task("verifying", total=len(rows))
            for r in rows:
                d = store.download_row(r["node_id"])
                p.update(task, advance=1)
                if not d or d["status"] not in ("complete", "skipped"):
                    continue        # a 'duplicate' row is covered by its twin
                path = Path(d["local_path"])
                if not path.exists():
                    missing += 1
                    con.print(f"[red]missing[/] {path}")
                elif md5_file(path) != r["md5"]:
                    bad += 1
                    con.print(f"[red]MD5 MISMATCH[/] {path}")
                else:
                    ok += 1
        con.print(f"[green]{ok} verified[/], {missing} missing, "
                  f"[{'red' if bad else 'green'}]{bad} corrupt[/]")
        # Completeness, not just integrity: anything Amazon held at the last scan
        # of this window that has never reached the disk.
        undone = store.unsettled_between(from_, to)
        if undone:
            con.print(f"[red]{len(undone)} file(s) in this window were never "
                      f"downloaded[/] -- run: apltr sync --from {from_} --to {to}")
            for r in undone[:10]:
                con.print(f"  [dim]{r['capture_local'][:10]}  {r['name']}[/]")
        if holes := store.scan_gaps(from_, to):
            con.print("[yellow]Never scanned, so unverifiable:[/] "
                      + ", ".join(f"{a}..{b}" for a, b in holes))
        con.print("[dim]Checks against the cache from the last scan. Files uploaded "
                  "to Amazon since then are found by running `sync` again.[/]")
        if bad or missing or undone or holes:
            raise typer.Exit(1)
    finally:
        store.close()


def main() -> None:
    app()


if __name__ == "__main__":
    main()
