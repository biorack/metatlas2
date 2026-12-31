"""Ingest health check: email when scheduled jobs stop running or their scron logs show failures.

Runs hourly from msdata's scrontab (``scripts/ingest/check_ingest_health.sh``) on
the host with ``/usr/bin/python3.11``, like the converter, so only the standard
library may be imported here.

Four kinds of problems are reported:

* **Stale jobs.** Each scheduled job writes a known line to its run log every
  time it runs (e.g. the converters' ``Successfully started file conversion``).
  If the newest such line is older than the job's threshold, the job has
  stopped running: a broken wrapper, an unreadable checkout or a disabled
  scrontab entry all look like this. The transfer from metabo-dtn is checked
  the same way, from the dtn04 rsync daemon's log: the newest *successful*
  session for each subdir.
* **A failed last run.** The LIMS file sync and the untargeted pipeline catch
  their errors and still log ``Successfully completed``, so for them the newest
  run (from its ``Successfully started`` line on) must also have no ``ERROR``
  line. The problem lasts until a run is clean.
* **New failure lines** in the scron ``-o`` logs and the rsync daemon log since
  the previous check: ``Permission denied``, ``DUE TO TIME LIMIT``,
  ``oom_kill``, ``command not found`` and ``Disk quota exceeded``, plus
  ``ERROR:`` lines in ``update_prod.log``. A ``#DISABLED`` entry in
  ``scrontab -l`` is reported too.
* **A stuck deploy.** ``update_prod.sh`` waits for CI to build the image of a
  new commit on main, logging ``... is not available yet ... Will retry`` every
  run. If it has waited longer than ``deploy_wait_hours`` (the CI build failed),
  production is still on the previous commit.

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
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, TypeVar

M2650 = "/global/cfs/cdirs/m2650"
DEFAULT_STATE_DIR = f"{M2650}/ingest_health"
DEFAULT_RECIPIENTS_FILE = "/global/cfs/cdirs/metatlas/raw_data/email_untargeted_errors-warnings"

#: Failure text in scron ``-o`` logs -> short label used in the report.
ERROR_PATTERNS = {
    "Permission denied": "Permission denied",
    "DUE TO TIME LIMIT": "killed at the time limit",
    "oom_kill": "out of memory",
    "command not found": "command not found",
    "Disk quota exceeded": "disk quota exceeded",
}
#: metatlas2 logs start lines with ``YYYY-MM-DD HH:MM:SS``; the rsync daemon with ``YYYY/MM/DD HH:MM:SS``.
_TIMESTAMP = re.compile(r"^(\d{4})[-/](\d{2})[-/](\d{2}) (\d{2}:\d{2}:\d{2})")
#: A line of the rsync daemon log: ``2026/12/22 10:40:02 [2858539] rsync to jgi/ from ...``.
_RSYNCD_LINE = re.compile(r"^\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2} \[(\d+)\] (.*)$")
_DEPLOY_WAITING = re.compile(r"Image \S+:sha-([0-9a-f]+) is not available yet")
#: The last line of a Python traceback, e.g. ``labkey.exceptions.ServerContextError: 502: Server Error``.
_EXCEPTION_LINE = re.compile(r"^[A-Za-z_][\w.]*(?:Error|Exception): ")
#: metatlas2's log level column for errors.
LOG_ERROR = " | ERROR | "

T = TypeVar("T")


@dataclass(frozen=True)
class FreshnessCheck:
    """A job that must have logged *marker* (or, without a marker, touched *path*) within *max_age_hours*.

    With *rsync_module*, *path* is the rsync daemon log and the job is the
    transfer into that module: it must have completed a session.
    With *run_start* and *run_failure*, the newest run (the lines from the newest
    *run_start* line on) must also contain no *run_failure* line.
    """

    name: str
    path: str
    max_age_hours: float
    marker: str | None = None
    rsync_module: str | None = None
    run_start: str | None = None
    run_failure: str | None = None


def default_freshness_checks(m2650: str = M2650) -> list[FreshnessCheck]:
    """The jobs on msdata's scrontab (``scripts/deploy/msdata.scrontab``) and their thresholds."""
    conv = f"{m2650}/file_converter_logs"
    unt = f"{m2650}/untargeted_logs"
    rsyncd = default_rsyncd_log(m2650)
    return [
        # metabo-dtn starts a transfer every 5 min; the longest sessions take about 50 min, and
        # dtn04 or network maintenance has paused them for up to 2 h.
        FreshnessCheck("transfer_jgi (metabo-dtn -> dtn04)", rsyncd, 2, rsync_module="jgi"),
        FreshnessCheck("transfer_egsb (metabo-dtn -> dtn04)", rsyncd, 2, rsync_module="egsb"),
        # Every */5 converter run logs "started", even one that finds the lock held.
        FreshnessCheck("jgi_converter", f"{conv}/jgi.log", 1, "Successfully started file conversion"),
        FreshnessCheck("egsb_converter", f"{conv}/egsb.log", 1, "Successfully started file conversion"),
        # Both log "Successfully completed" even after a failed step, so a run must also be error-free.
        FreshnessCheck("lims_file_sync (nightly)", f"{unt}/lims_update.log", 26,
                       "Successfully completed LIMS file sync",
                       run_start="Successfully started LIMS file sync", run_failure=LOG_ERROR),
        FreshnessCheck("untargeted_pipeline", f"{unt}/untargeted_pipeline.log", 5,
                       "Successfully completed run_untargeted_pipeline.py",
                       run_start="Successfully started run_untargeted_pipeline.py", run_failure=LOG_ERROR),
        # The progress sync prints one line per run (every 15 min) to its scron log.
        FreshnessCheck("progress_sync", f"{unt}/progress_sync_scron.out", 1),
    ]


MYSQL_BACKUP_LOG = "/global/cfs/cdirs/metatlas/mysql_backups/mysql_backup.log"


def default_rsyncd_log(m2650: str = M2650) -> str:
    """The dtn04 rsync daemon's log (``log file`` in scripts/ingest/rsyncd.dtn04.nersc.gov.conf)."""
    return f"{m2650}/rsyncd/logs/rsyncd.dtn04.nersc.gov.log"


def default_deploy_log(m2650: str = M2650) -> str:
    """``update_prod.sh``'s scron ``-o`` log."""
    return f"{m2650}/deploy_logs/update_prod.log"


def default_extra_patterns(m2650: str = M2650) -> dict[str, dict[str, str]]:
    """Failure text reported only for one log: ``{path: {pattern: label}}``."""
    # update_prod.sh logs every failure (its own checks and any failed command) as "ERROR: ...".
    return {default_deploy_log(m2650): {"ERROR:": "deploy failed"}}


def default_scron_logs(m2650: str = M2650, mysql_backup_log: str = MYSQL_BACKUP_LOG) -> list[str]:
    """Logs to scan for new failure lines: msdata's scron ``-o`` files (scripts/deploy/msdata.scrontab)
    and the dtn04 rsync daemon's log."""
    return [
        f"{m2650}/file_converter_logs/scrontab_jgi.log",
        f"{m2650}/file_converter_logs/scrontab_egsb.log",
        f"{m2650}/untargeted_logs/lims_update_scron.log",
        f"{m2650}/untargeted_logs/untargeted_pipeline_scron.log",
        f"{m2650}/untargeted_logs/progress_sync_scron.out",
        f"{m2650}/aws_s3_sync_log/scrontab_jgi.log",
        f"{m2650}/aws_s3_sync_log/scrontab_egsb.log",
        f"{m2650}/aws_s3_sync_log/scrontab_full.log",
        default_deploy_log(m2650),
        f"{m2650}/ingest_health/weekly_reports.log",
        mysql_backup_log,
        default_rsyncd_log(m2650),
    ]


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def line_time(line: str) -> float | None:
    """Epoch time of a log line starting ``YYYY-MM-DD HH:MM:SS`` or ``YYYY/MM/DD HH:MM:SS`` (local time)."""
    m = _TIMESTAMP.match(line)
    if not m:
        return None
    return datetime.strptime("{}-{}-{} {}".format(*m.groups()), "%Y-%m-%d %H:%M:%S").timestamp()


def _search_log(path: str, find: Callable[[list[str]], T | None],
                tail_bytes: int = 4 * 1024 * 1024) -> T | None:
    """Apply *find* to the end of *path*, then all of it, then ``path.1`` (after rotation)."""
    for candidate in (path, f"{path}.1"):
        try:
            size = os.path.getsize(candidate)
            with open(candidate, "rb") as fh:
                for start in (max(0, size - tail_bytes), 0):
                    fh.seek(start)
                    found = find(fh.read().decode("utf-8", errors="replace").splitlines())
                    if found is not None:
                        return found
                    if start == 0:
                        break
        except OSError:
            continue
    return None


def last_marker_time(path: str, marker: str, tail_bytes: int = 4 * 1024 * 1024) -> float | None:
    """Epoch time of the newest timestamped line containing *marker* in *path* (then ``path.1``)."""
    def find(lines: list[str]) -> float | None:
        for line in reversed(lines):
            if marker in line:
                seen = line_time(line)
                if seen is not None:
                    return seen
        return None

    return _search_log(path, find, tail_bytes)


def last_rsync_transfer_time(path: str, module: str, tail_bytes: int = 4 * 1024 * 1024) -> float | None:
    """End time of the newest successful session into *module* in the rsync daemon log *path*.

    The daemon logs ``rsync to <module>/ from ...`` when a session starts and, under the same
    ``[pid]``, ``sent N bytes  received N bytes  total size N`` only when it exits without error
    (a failed or killed session logs ``rsync error: ...`` instead).
    """
    def find(lines: list[str]) -> float | None:
        ended: dict[str, float] = {}  # pid -> end time of a later, successful session
        for line in reversed(lines):
            m = _RSYNCD_LINE.match(line)
            if not m:
                continue
            pid, text = m.groups()
            if text.startswith("sent ") and " bytes  received " in text:
                seen = line_time(line)
                if seen is not None:
                    ended[pid] = seen
            elif text.startswith("rsync to "):
                end = ended.pop(pid, None)  # this session's end, if it succeeded (pids are reused)
                if end is not None and text.startswith(f"rsync to {module}/ "):
                    return end
        return None

    return _search_log(path, find, tail_bytes)


def last_run_failures(path: str, run_start: str, run_failure: str,
                      tail_bytes: int = 4 * 1024 * 1024) -> tuple[float, list[str], list[str]] | None:
    """The newest run in *path*: its start time, its *run_failure* lines and its exception lines.

    The run is everything from the newest timestamped *run_start* line to the end of the log.
    """
    def find(lines: list[str]) -> tuple[float, list[str], list[str]] | None:
        for i in range(len(lines) - 1, -1, -1):
            if run_start in lines[i]:
                started = line_time(lines[i])
                if started is None:
                    continue
                run = lines[i + 1:]
                return (started, [ln.strip() for ln in run if run_failure in ln],
                        [ln.strip() for ln in run if _EXCEPTION_LINE.match(ln)])
        return None

    return _search_log(path, find, tail_bytes)


def check_last_run(checks: list[FreshnessCheck], max_examples: int = 2) -> dict[str, str]:
    """``{problem key: message}`` for jobs whose newest run logged a failure line."""
    problems: dict[str, str] = {}
    for check in checks:
        if not (check.run_start and check.run_failure):
            continue
        found = last_run_failures(check.path, check.run_start, check.run_failure)
        if found is None or not found[1]:
            continue
        started, failures, exceptions = found
        examples = "\n      ".join(ln[:300] for ln in [*failures[:max_examples], *exceptions[-1:]])
        problems[f"failed:{check.name}"] = (
            f"{check.name}: the last run ({datetime.fromtimestamp(started):%Y-%m-%d %H:%M}) logged "
            f"{len(failures)} error line(s). Log: {check.path}\n      {examples}")
    return problems


def check_deploy_waiting(path: str, now: float, max_hours: float) -> dict[str, str]:
    """A problem if ``update_prod.sh`` has waited more than *max_hours* for the same commit's image.

    Reads back from the end of the log to the last ``Deployed`` line: the oldest ``not available yet``
    line for the newest waiting commit is when the wait began.
    """
    def find(lines: list[str]) -> tuple[str, float] | None:
        sha, since = None, None
        for line in reversed(lines):
            if " Deployed " in line:
                break
            m = _DEPLOY_WAITING.search(line)
            if not m:
                continue
            if sha is None:
                sha = m.group(1)
            elif m.group(1) != sha:
                break
            since = line_time(line) or since
        return (sha, since) if sha and since else None

    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            fh.seek(max(0, size - 1024 * 1024))
            waiting = find(fh.read().decode("utf-8", errors="replace").splitlines())
    except OSError:
        return {}
    if waiting is None or now - waiting[1] <= max_hours * 3600:
        return {}
    sha, since = waiting
    return {"stale:update_prod": (
        f"update_prod: has waited {(now - since) / 3600:.1f} h (since {datetime.fromtimestamp(since):%Y-%m-%d %H:%M}) "
        f"for image sha-{sha}; did its CI build fail? Production is still on the previous commit. Log: {path}")}


def check_freshness(checks: list[FreshnessCheck], now: float) -> dict[str, str]:
    """``{problem key: message}`` for jobs whose newest heartbeat is too old (or missing)."""
    problems: dict[str, str] = {}
    for check in checks:
        if check.rsync_module is not None:
            seen = last_rsync_transfer_time(check.path, check.rsync_module)
        elif check.marker is None:
            try:
                seen: float | None = os.path.getmtime(check.path)
            except OSError:
                seen = None
        else:
            seen = last_marker_time(check.path, check.marker)
        if seen is None:
            what = "successful session" if check.rsync_module else "run"
            problems[f"stale:{check.name}"] = f"{check.name}: no {what} found in {check.path}"
        elif now - seen > check.max_age_hours * 3600:
            age = (now - seen) / 3600
            problems[f"stale:{check.name}"] = (
                f"{check.name}: last ran {age:.1f} h ago ({datetime.fromtimestamp(seen):%Y-%m-%d %H:%M}), "
                f"threshold {check.max_age_hours:g} h. Log: {check.path}")
    return problems


def scan_new_errors(paths: list[str], offsets: dict[str, int], max_examples: int = 3,
                    extra_patterns: dict[str, dict[str, str]] | None = None) -> dict[str, str]:
    """Failure lines added to each log since *offsets* (updated in place).

    ``ERROR_PATTERNS`` apply to every log, *extra_patterns* (``{path: {pattern: label}}``) to one.
    A file seen for the first time is only recorded (its history is not reported);
    a file that shrank (rotated or truncated) is read from the start.
    """
    extra_patterns = extra_patterns or {}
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
        for pattern, label in {**ERROR_PATTERNS, **extra_patterns.get(path, {})}.items():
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
    extra_patterns: dict[str, dict[str, str]] | None = None,
    deploy_log: str | None = None,
    deploy_wait_hours: float = 2,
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
    problems = {
        **check_freshness(freshness, now),
        **check_last_run(freshness),
        **scan_new_errors(scron_logs, offsets, extra_patterns=extra_patterns),
        **(check_deploy_waiting(deploy_log, now, deploy_wait_hours) if deploy_log else {}),
        **disabled_check(),
    }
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
    p.add_argument("--deploy_wait_hours", type=float, default=2,
                   help="Alert when update_prod.sh has waited this long for a commit's CI image.")
    p.add_argument("--dry_run", "--dry-run", dest="dry_run", action="store_true",
                   help="Print the report; send nothing and keep the state unchanged.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    checks = default_freshness_checks(args.m2650_dir)
    if args.max_age_hours is not None:
        checks = [replace(c, max_age_hours=args.max_age_hours) for c in checks]
    return run_health_check(
        state_dir=args.state_dir,
        recipients_file=args.recipients_file,
        freshness=checks,
        scron_logs=default_scron_logs(args.m2650_dir),
        extra_patterns=default_extra_patterns(args.m2650_dir),
        deploy_log=default_deploy_log(args.m2650_dir),
        deploy_wait_hours=args.deploy_wait_hours,
        repeat_hours=args.repeat_hours,
        dry_run=args.dry_run,
        sender=os.environ.get("METATLAS2_REPORT_SENDER") or None,
    )


if __name__ == "__main__":
    sys.exit(main())
