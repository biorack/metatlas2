"""Command line for progress tracking: ``metatlas2.sh progress {sync,setup-sheet,set-type,show}``.

``sync`` folds new event files into ``<progress_dir>/state.json`` and writes
the rows they touched to the "Metabolomics_Tracking" spreadsheet. It runs
from scron every 15 minutes; only one sync runs at a time (``sync.lock``).
"""

from __future__ import annotations

import argparse
import fcntl
import os
import sys
from pathlib import Path
from typing import Any

import metatlas2.progress.config as pcfg
from metatlas2.progress.events import DONE, ensure_shared_dir, read_event, record
from metatlas2.progress.sheet import DryRunBackend, GspreadBackend, local_time, setup_spreadsheet, sync_sheet
from metatlas2.progress.state import ProgressState, split_projects


def _progress_dir() -> Path:
    root = pcfg.progress_dir()
    if root is None:
        raise SystemExit("Error: METATLAS_DATA_DIR (or METATLAS2_PROGRESS_DIR) is not set.")
    return root


def _open_spreadsheet(spreadsheet_id: str | None = None) -> Any:
    import metatlas2.shared_tools.google_sheets as gsh

    sheet_id = spreadsheet_id or pcfg.spreadsheet_id()
    try:
        return gsh.open_spreadsheet(sheet_id)
    except Exception as err:
        if type(err).__name__ in ("PermissionError", "APIError", "SpreadsheetNotFound"):
            email = gsh.service_account_email()
            raise SystemExit(
                f"Error: cannot open spreadsheet {sheet_id}: {err}\n"
                f"Share it as Editor with the service account{f' ({email})' if email else ''}."
            ) from err
        raise


def _month_of(path: Path) -> str:
    return f"{path.parent.parent.name}/{path.parent.name}"


def fold_new_events(state: ProgressState, events_dir: Path) -> tuple[set[tuple[str, str]], dict[str, list[str]]]:
    """Apply unprocessed event files to *state*. Returns (touched units, processed names by month)."""
    touched: set[tuple[str, str]] = set()
    processed: dict[str, list[str]] = {}
    for month, path in state.new_event_files(events_dir):
        event = read_event(path)
        if event is None:
            print(f"Skipping unreadable or invalid event file {path}", file=sys.stderr)
        else:
            touched |= state.apply(event, path.name)
        processed.setdefault(month, []).append(path.name)
    return touched, processed


def all_units(state: ProgressState) -> set[tuple[str, str]]:
    """Every tracked unit, as touched tokens (for ``sync --all``)."""
    touched = {("untargeted", p) for p in state.data["untargeted"]}
    touched |= {("standards", n) for n in state.data["standards"]}
    touched |= {("run", k) for k in state.data["targeted_runs"]}
    touched |= {("analysis", k) for k in state.data["targeted_analyses"]}
    touched |= {("project", p) for p in state.data["untargeted"]}
    touched |= {("project", r["project"]) for r in state.data["targeted_runs"].values()}
    touched |= {("project", p) for e in state.data["standards"].values()
                for p in split_projects(e["meta"].get("project"))}
    return touched


def cmd_sync(args: argparse.Namespace) -> int:
    root = _progress_dir()
    # Analysts (manual syncs) and msdata (scron) share this folder and its files.
    ensure_shared_dir(root)
    with open(root / "sync.lock", "a") as lock:
        try:
            os.chmod(root / "sync.lock", 0o664)
        except OSError:  # not ours: someone else created it, already shared
            pass
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another progress sync is running; exiting.")
            return 0
        state_path = root / "state.json"
        state = ProgressState.load(state_path)
        events_dir = pcfg.events_dir()
        touched, processed = fold_new_events(state, events_dir)
        if args.all:
            touched |= all_units(state)
        n_events = sum(len(v) for v in processed.values())

        spreadsheet = _open_spreadsheet(args.spreadsheet_id)
        backend: Any = GspreadBackend(spreadsheet)
        recorded: list[Path] = []

        def record_reclassify(project: str, scope: dict[str, Any]) -> tuple[dict[str, Any], str] | None:
            path = record("targeted", project, "reclassify", DONE, source="sheet", **scope)
            event = read_event(path) if path is not None else None
            if event is None:
                return None
            recorded.append(path)
            return event, path.name

        if args.dry_run:
            backend = DryRunBackend(backend)
        report = sync_sheet(backend, state, touched, None if args.dry_run else record_reclassify)
        print(f"{n_events} new event(s); {report.summary()}")
        for line in report.reclassified:
            print(f"  reclassified (Type changed in sheet): {line}")
        if args.dry_run:
            print("Dry run: state not saved.")
            return 0
        for month, names in processed.items():
            state.mark_processed(month, names)
        for path in recorded:
            state.mark_processed(_month_of(path), [path.name])
        state.close_old_months(events_dir)
        state.save(state_path)
    return 0


def cmd_setup_sheet(args: argparse.Namespace) -> int:
    spreadsheet = _open_spreadsheet(args.spreadsheet_id)
    for line in setup_spreadsheet(spreadsheet):
        print(line)
    print(f"Spreadsheet: https://docs.google.com/spreadsheets/d/{spreadsheet.id}")
    return 0


def cmd_set_type(args: argparse.Namespace) -> int:
    if bool(args.polarity) != bool(args.atlas):
        raise SystemExit("Error: give both --polarity and --atlas (one analysis), or neither (the whole run).")
    if not pcfg.enabled():
        raise SystemExit("Error: progress recording is off (METATLAS2_PROGRESS=off or portable mode).")
    path = record("targeted", args.project, "reclassify", DONE, source="cli", rta=args.rta, tga=args.tga,
                  polarity=args.polarity, atlas=args.atlas, type=args.type)
    if path is None:
        raise SystemExit("Error: could not record the event (see the warning above).")
    what = f"{args.polarity} {args.atlas}" if args.polarity else "all analyses"
    print(f"Recorded: RTA{args.rta}/TGA{args.tga} ({what}) of {args.project} -> {args.type}.")
    print("The row(s) move at the next 'progress sync'.")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    state = ProgressState.load(_progress_dir() / "state.json")
    fold_new_events(state, pcfg.events_dir())  # in memory only: include events not yet synced
    rows = state.unit_events(args.unit)
    if not rows:
        print(f"No progress events for {args.unit!r}.")
        return 1
    for label, step, rec in rows:
        detail = f"  {rec['detail']}" if rec.get("detail") else ""
        print(f"{local_time(rec.get('ts', '')):<16}  {label:<38} {step:<22} {rec['status']:<12} "
              f"{rec.get('user', ''):<10}{detail}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="metatlas2.sh progress", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("sync", help="Fold new events and update the tracking spreadsheet.")
    p.add_argument("--dry-run", action="store_true", help="Print the sheet changes; write and save nothing.")
    p.add_argument("--all", action="store_true",
                   help="Rewrite every tracked row, re-adding rows people deleted (e.g. for a fresh sheet).")
    p.add_argument("--spreadsheet-id", help="Spreadsheet to use instead of the configured one.")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("setup-sheet", help="Create the tracking tabs in a spreadsheet (idempotent).")
    p.add_argument("--spreadsheet-id", help="Spreadsheet to set up instead of the configured one.")
    p.set_defaults(func=cmd_setup_sheet)

    p = sub.add_parser("set-type", help="Move a targeted run (or one analysis) between Targeted and Custom.")
    p.add_argument("type", choices=("custom", "standard"))
    p.add_argument("--project", required=True)
    p.add_argument("--rta", type=int, required=True)
    p.add_argument("--tga", type=int, required=True)
    p.add_argument("--polarity", help="With --atlas: only this analysis.")
    p.add_argument("--atlas", help="With --polarity: only this analysis.")
    p.set_defaults(func=cmd_set_type)

    p = sub.add_parser("show", help="Print the latest status of each step of a project or standards run.")
    p.add_argument("unit", help="Project name or standards run name.")
    p.set_defaults(func=cmd_show)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
