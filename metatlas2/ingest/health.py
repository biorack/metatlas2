"""Ingest health check: email when scheduled jobs stop running or their scron logs show failures.

Runs hourly from msdata's scrontab (``scripts/ingest/check_ingest_health.sh``) on
the host with ``/usr/bin/python3.11``, like the converter, so only the standard
library may be imported here.

Two kinds of problems are reported:

* **Stale jobs.** Each scheduled job writes a known line to its run log every
  time it runs (e.g. the converters' ``Successfully started file conversion``).
  If the newest such line is older than the job's threshold, the job has
  stopped running: a broken wrapper, an unreadable checkout or a disabled
  scrontab entry all look like this.
* **New failure lines** in the scron ``-o`` logs since the previous check:
  ``Permission denied``, ``DUE TO TIME LIMIT``, ``oom_kill`` and ``command not
  found``. A ``#DISABLED`` entry in ``scrontab -l`` is reported too.

One email goes out when the set of problems changes, again every
``repeat_hours`` while it persists, and once more when everything is healthy
again. The state (log offsets, what was last reported) is kept in a JSON
file in ``state_dir``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

M2650 = "/global/cfs/cdirs/m2650"
DEFAULT_STATE_DIR = f"{M2650}/ingest_health"
DEFAULT_RECIPIENTS_FILE = "/global/cfs/cdirs/metatlas/raw_data/email_untargeted_errors-warnings"

#: Failure text in scron ``-o`` logs -> short label used in the report.
ERROR_PATTERNS = {
    "Permission denied": "Permission denied",
    "DUE TO TIME LIMIT": "killed at the time limit",
    "oom_kill": "out of memory",
    "command not found": "command not found",
}
_TIMESTAMP = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


@dataclass(frozen=True)
class FreshnessCheck:
    """A job that must have logged *marker* (or, without a marker, touched *path*) within *max_age_hours*."""

    name: str
    path: str
    max_age_hours: float
    marker: str | None = None


def default_freshness_checks(m2650: str = M2650) -> list[FreshnessCheck]:
    """The jobs on msdata's scrontab (``scripts/deploy/msdata.scrontab``) and their thresholds."""
    conv = f"{m2650}/file_converter_logs"
    unt = f"{m2650}/untargeted_logs"
    return [
        # Every */5 converter run logs "started", even one that finds the lock held.
        FreshnessCheck("jgi_converter", f"{conv}/jgi.log", 1, "Successfully started file conversion"),
        FreshnessCheck("egsb_converter", f"{conv}/egsb.log", 1, "Successfully started file conversion"),
        FreshnessCheck("lims_file_sync (nightly)", f"{unt}/lims_update.log", 26,
                       "Successfully completed LIMS file sync"),
        FreshnessCheck("untargeted_pipeline", f"{unt}/untargeted_pipeline.log", 5,
                       "Successfully completed run_untargeted_pipeline.py"),
        # The progress sync prints one line per run (every 15 min) to its scron log.
        FreshnessCheck("progress_sync", f"{unt}/progress_sync_scron.out", 1),
    ]


MYSQL_BACKUP_LOG = "/global/cfs/cdirs/metatlas/mysql_backups/mysql_backup.log"


def default_scron_logs(m2650: str = M2650, mysql_backup_log: str = MYSQL_BACKUP_LOG) -> list[str]:
    """scron ``-o`` files to scan for new failure lines (see scripts/deploy/msdata.scrontab)."""
    return [
        f"{m2650}/file_converter_logs/scrontab_jgi.log",
        f"{m2650}/file_converter_logs/scrontab_egsb.log",
        f"{m2650}/untargeted_logs/lims_update_scron.log",
        f"{m2650}/untargeted_logs/untargeted_pipeline_scron.log",
        f"{m2650}/untargeted_logs/progress_sync_scron.out",
        f"{m2650}/aws_s3_sync_log/scrontab_jgi.log",
        f"{m2650}/aws_s3_sync_log/scrontab_egsb.log",
        f"{m2650}/aws_s3_sync_log/scrontab_full.log",
        f"{m2650}/deploy_logs/update_prod.log",
        f"{m2650}/ingest_health/weekly_reports.log",
        mysql_backup_log,
    ]


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def last_marker_time(path: str, marker: str, tail_bytes: int = 4 * 1024 * 1024) -> float | None:
    """Epoch time of the newest line containing *marker* in *path* (then ``path.1``, after rotation).

    Lines must start with ``YYYY-MM-DD HH:MM:SS`` (local time), as metatlas2's logs do.
    """
    for candidate in (path, f"{path}.1"):
        try:
            size = os.path.getsize(candidate)
            with open(candidate, "rb") as fh:
                for start in (max(0, size - tail_bytes), 0):
                    fh.seek(start)
                    lines = fh.read().decode("utf-8", errors="replace").splitlines()
                    for line in reversed(lines):
                        if marker in line:
                            m = _TIMESTAMP.match(line)
                            if m:
                                return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
                    if start == 0:
                        break
        except OSError:
            continue
    return None


def check_freshness(checks: list[FreshnessCheck], now: float) -> dict[str, str]:
    """``{problem key: message}`` for jobs whose newest heartbeat is too old (or missing)."""
    problems: dict[str, str] = {}
    for check in checks:
        if check.marker is None:
            try:
                seen: float | None = os.path.getmtime(check.path)
            except OSError:
                seen = None
        else:
            seen = last_marker_time(check.path, check.marker)
        if seen is None:
            problems[f"stale:{check.name}"] = f"{check.name}: no run found in {check.path}"
        elif now - seen > check.max_age_hours * 3600:
            age = (now - seen) / 3600
            problems[f"stale:{check.name}"] = (
                f"{check.name}: last ran {age:.1f} h ago ({datetime.fromtimestamp(seen):%Y-%m-%d %H:%M}), "
                f"threshold {check.max_age_hours:g} h. Log: {check.path}")
    return problems


def scan_new_errors(paths: list[str], offsets: dict[str, int], max_examples: int = 3) -> dict[str, str]:
    """Failure lines added to each scron log since *offsets* (updated in place).

    A file seen for the first time is only recorded (its history is not reported);
    a file that shrank (rotated or truncated) is read from the start.
    """
    problems: dict[str, str] = {}
    for path in paths:
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        if path not in offsets:
            offsets[path] = size
            continue
        start = offsets[path] if offsets[path] <= size else 0
        offsets[path] = size
        if size == start:
            continue
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                new = fh.read(size - start).decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for pattern, label in ERROR_PATTERNS.items():
            hits = [line.strip() for line in new if pattern in line]
            if hits:
                examples = "\n      ".join(h[:300] for h in hits[-max_examples:])
                problems[f"errors:{path}:{label}"] = (
                    f"{os.path.basename(path)}: {len(hits)} new '{label}' line(s) in {path}\n      {examples}")
    return problems


def check_disabled_scrontab(scrontab: str = "scrontab") -> dict[str, str]:
    """Entries Slurm has commented out as ``#DISABLED`` in the current user's scrontab."""
    if shutil.which(scrontab) is None:
        return {}
    try:
        res = subprocess.run([scrontab, "-l"], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    disabled = [line.strip() for line in res.stdout.splitlines() if line.startswith("#DISABLED")]
    return {f"disabled:{line}": f"scrontab entry disabled by Slurm: {line[:300]}" for line in disabled}


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def read_recipients(path: str) -> list[str]:
    """Addresses from a recipients file (whitespace-separated; ``#`` comments and blank lines ignored)."""
    out: list[str] = []
    for line in Path(path).read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        out.extend(line.split())
    return out


def send_mail(subject: str, body: str, recipients: list[str], sender: str | None = None) -> None:
    """Send *body* with ``mailx`` (as the legacy report scripts do)."""
    cmd = ["mailx", "-S", "sendwait", "-s", subject]
    if sender:
        cmd += ["-R", sender]
    subprocess.run(cmd + recipients, input=body, text=True, check=True, timeout=120)


def load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
    os.replace(tmp, path)


def decide(problems: dict[str, str], state: dict, now: float, repeat_hours: float) -> str | None:
    """What to send: ``"alert"``, ``"recovered"`` or ``None`` (and update *state* accordingly)."""
    previous = set(state.get("reported", []))
    if problems:
        changed = set(problems) != previous
        overdue = now - float(state.get("reported_at", 0)) >= repeat_hours * 3600
        if changed or overdue:
            state["reported"] = sorted(problems)
            state["reported_at"] = now
            return "alert"
        return None
    if previous:
        state["reported"] = []
        state["reported_at"] = now
        return "recovered"
    return None


def format_report(problems: dict[str, str], host: str) -> tuple[str, str]:
    subject = f"metatlas2 ingest health: {len(problems)} problem(s)"
    stale = [v for k, v in sorted(problems.items()) if k.startswith("stale:")]
    other = [v for k, v in sorted(problems.items()) if not k.startswith("stale:")]
    lines = [f"Ingest health check on {host} at {datetime.now():%Y-%m-%d %H:%M}.", ""]
    if stale:
        lines += ["Jobs that stopped running:", *[f"  - {s}" for s in stale], ""]
    if other:
        lines += ["New failures in scheduled-job logs:", *[f"  - {s}" for s in other], ""]
    lines += ["See docs/raw_data_ingest.md (Health check) for what to look at first.",
              "You will get one more email when this changes or is resolved."]
    return subject, "\n".join(lines) + "\n"


def run_health_check(
    state_dir: str,
    recipients_file: str | None,
    freshness: list[FreshnessCheck],
    scron_logs: list[str],
    now: float | None = None,
    repeat_hours: float = 24,
    dry_run: bool = False,
    sender: str | None = None,
    mailer: Callable[[str, str, list[str], str | None], None] = send_mail,
    disabled_check: Callable[[], dict[str, str]] = check_disabled_scrontab,
    out=None,
) -> int:
    """Run all checks and email if needed.

    Returns:
        0 when the check ran (problems are reported by email, not by the exit
        code, so the shell wrapper can tell a crash apart); with *dry_run*,
        1 if there are problems.
    """
    now = time.time() if now is None else now
    out = sys.stdout if out is None else out
    state_path = Path(state_dir) / "state.json"
    state = load_state(state_path)
    offsets = dict(state.get("offsets", {}))
    problems = {**check_freshness(freshness, now), **scan_new_errors(scron_logs, offsets), **disabled_check()}
    action = decide(problems, state, now, repeat_hours)
    host = os.uname().nodename
    subject = body = ""
    if action == "alert":
        subject, body = format_report(problems, host)
    elif action == "recovered":
        subject, body = "metatlas2 ingest health: all jobs healthy again", (
            f"All checked jobs on {host} are running normally again ({datetime.now():%Y-%m-%d %H:%M}).\n")
    for msg in problems.values():
        print(f"PROBLEM {msg}", file=out)
    if not problems:
        print("OK: all checked jobs are running", file=out)
    if dry_run:
        if action:
            print(f"[dry-run] would email: {subject}", file=out)
        return 1 if problems else 0
    if action:
        if recipients_file:
            mailer(subject, body, read_recipients(recipients_file), sender)
            print(f"Emailed: {subject}", file=out)
        else:
            print(f"No recipients file; not emailed: {subject}", file=out)
    state["offsets"] = offsets
    save_state(state_path, state)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Email when metatlas2 ingest jobs stop running or fail.")
    p.add_argument("--m2650_dir", default=M2650, help="Root of the job logs.")
    p.add_argument("--state_dir", default=DEFAULT_STATE_DIR)
    p.add_argument("--recipients_file", default=os.environ.get("HEALTH_RECIPIENTS_FILE", DEFAULT_RECIPIENTS_FILE))
    p.add_argument("--repeat_hours", type=float, default=24, help="Re-send while a problem persists this long.")
    p.add_argument("--max_age_hours", type=float, default=None,
                   help="Override every job's staleness threshold (for testing the alert).")
    p.add_argument("--dry_run", "--dry-run", dest="dry_run", action="store_true",
                   help="Print the report; send nothing and keep the state unchanged.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    checks = default_freshness_checks(args.m2650_dir)
    if args.max_age_hours is not None:
        checks = [FreshnessCheck(c.name, c.path, args.max_age_hours, c.marker) for c in checks]
    return run_health_check(
        state_dir=args.state_dir,
        recipients_file=args.recipients_file,
        freshness=checks,
        scron_logs=default_scron_logs(args.m2650_dir),
        repeat_hours=args.repeat_hours,
        dry_run=args.dry_run,
        sender=os.environ.get("METATLAS2_REPORT_SENDER") or None,
    )


if __name__ == "__main__":
    sys.exit(main())
