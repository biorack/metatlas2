"""Tests for metatlas2.ingest.health (hourly ingest health check)."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path

from metatlas2.ingest import health

REPO = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 21, 12, 0, 0).timestamp()


def _stamp(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")


def _log(path: Path, *entries: tuple[float, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as fh:
        for epoch, text in entries:
            fh.write(f"{_stamp(epoch)} | metatlas2 | INFO | {text}\n")


class Mailer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, list[str]]] = []

    def __call__(self, subject, body, recipients, sender=None) -> None:
        self.sent.append((subject, body, recipients))


def _setup(tmp_path: Path, converter_age_h: float = 0.1):
    conv = tmp_path / "file_converter_logs" / "jgi.log"
    _log(conv, (NOW - 10 * 3600, "Successfully started file conversion for jgi"),
         (NOW - converter_age_h * 3600, "Successfully started file conversion for jgi"))
    checks = [health.FreshnessCheck("jgi_converter", str(conv), 1, "Successfully started file conversion")]
    scron = tmp_path / "scrontab_jgi.log"
    scron.write_text("")
    recipients = tmp_path / "recipients"
    recipients.write_text("# ingest alerts\na@example.org b@example.org\n\nc@example.org\n")
    return checks, scron, recipients


def _run(tmp_path, checks, scron, recipients, mailer, now=NOW, **kw):
    return health.run_health_check(str(tmp_path / "state"), str(recipients), checks, [str(scron)], now=now,
                                   mailer=mailer, disabled_check=lambda: {}, **kw)


def test_last_marker_time_reads_newest_line_and_rotated_file(tmp_path):
    log = tmp_path / "x.log"
    _log(log, (NOW - 7200, "Successfully completed LIMS file sync"), (NOW - 60, "something else"))
    assert health.last_marker_time(str(log), "Successfully completed") == NOW - 7200
    rotated = tmp_path / "y.log"
    rotated.write_text("")
    _log(tmp_path / "y.log.1", (NOW - 300, "Successfully completed LIMS file sync"))
    assert health.last_marker_time(str(rotated), "Successfully completed") == NOW - 300
    assert health.last_marker_time(str(tmp_path / "missing.log"), "x") is None


def test_healthy_sends_nothing(tmp_path):
    checks, scron, recipients = _setup(tmp_path)
    mailer = Mailer()
    assert _run(tmp_path, checks, scron, recipients, mailer) == 0
    assert mailer.sent == []


def test_stale_job_alerts_once_then_recovers(tmp_path):
    checks, scron, recipients = _setup(tmp_path, converter_age_h=3)
    mailer = Mailer()
    _run(tmp_path, checks, scron, recipients, mailer)
    [(subject, body, to)] = mailer.sent
    assert subject == "metatlas2 ingest health: 1 problem(s)"
    assert "jgi_converter: last ran 3.0 h ago" in body and to == ["a@example.org", "b@example.org", "c@example.org"]

    _run(tmp_path, checks, scron, recipients, mailer, now=NOW + 3600)  # same problem: no repeat
    assert len(mailer.sent) == 1
    _run(tmp_path, checks, scron, recipients, mailer, now=NOW + 25 * 3600)  # still broken a day later
    assert len(mailer.sent) == 2

    _log(Path(checks[0].path), (NOW + 25 * 3600, "Successfully started file conversion for jgi"))
    _run(tmp_path, checks, scron, recipients, mailer, now=NOW + 25 * 3600 + 60)
    assert mailer.sent[-1][0] == "metatlas2 ingest health: all jobs healthy again"
    _run(tmp_path, checks, scron, recipients, mailer, now=NOW + 26 * 3600)
    assert len(mailer.sent) == 3


def test_new_scron_failures_are_reported_but_not_history(tmp_path):
    checks, scron, recipients = _setup(tmp_path)
    scron.write_text("line 11: /path/metatlas2.sh: Permission denied\n")  # before the first check
    mailer = Mailer()
    _run(tmp_path, checks, scron, recipients, mailer)
    assert mailer.sent == []  # first sight of a file only records its size

    with open(scron, "a") as fh:
        fh.write("line 11: /path/metatlas2.sh: Permission denied\n" * 3)
        fh.write("[2026-12-21T00:14:09.066] error: *** JOB 1 CANCELLED AT 2026-12-21 DUE TO TIME LIMIT ***\n")
    _run(tmp_path, checks, scron, recipients, mailer, now=NOW + 60)
    [(subject, body, _)] = mailer.sent
    assert subject == "metatlas2 ingest health: 2 problem(s)"
    assert "3 new 'Permission denied' line(s)" in body and "1 new 'killed at the time limit' line(s)" in body

    _run(tmp_path, checks, scron, recipients, mailer, now=NOW + 120)  # no new lines: recovered
    assert mailer.sent[-1][0].endswith("all jobs healthy again")

    scron.write_text("oom_kill event\n")  # rotated/truncated: read from the start
    _run(tmp_path, checks, scron, recipients, mailer, now=NOW + 180)
    assert "out of memory" in mailer.sent[-1][1]


def test_dry_run_sends_and_saves_nothing(tmp_path, capsys):
    checks, scron, recipients = _setup(tmp_path, converter_age_h=3)
    mailer = Mailer()
    assert _run(tmp_path, checks, scron, recipients, mailer, dry_run=True) == 1
    assert mailer.sent == [] and not (tmp_path / "state").exists()
    out = capsys.readouterr().out
    assert "PROBLEM jgi_converter" in out and "[dry-run] would email" in out


def test_progress_sync_check_uses_file_mtime(tmp_path):
    out = tmp_path / "progress_sync_scron.out"
    out.write_text("0 new event(s); no changes\n")
    os.utime(out, (NOW - 7200, NOW - 7200))
    check = health.FreshnessCheck("progress_sync", str(out), 1)
    assert "stale:progress_sync" in health.check_freshness([check], NOW)
    assert health.check_freshness([check], NOW - 3600) == {}


def test_default_checks_cover_scheduled_jobs():
    names = [c.name for c in health.default_freshness_checks("/m")]
    assert names[:2] == ["jgi_converter", "egsb_converter"] and "untargeted_pipeline" in names
    assert "/m/untargeted_logs/lims_update_scron.log" in health.default_scron_logs("/m")


def test_shell_wrapper_runs_module_on_host_python(tmp_path):
    """scripts/ingest/check_ingest_health.sh runs the module from its own checkout (dry run, no mail)."""
    env = {**os.environ, "METATLAS2_HOST_PYTHON": os.environ.get("PYTHON", "python3")}
    res = subprocess.run(
        [str(REPO / "scripts" / "ingest" / "check_ingest_health.sh"), "--dry_run",
         "--m2650_dir", str(tmp_path), "--state_dir", str(tmp_path / "state")],
        capture_output=True, text=True, env=env, check=False)
    assert res.returncode == 1  # every job is "stale" in an empty log dir
    assert "PROBLEM jgi_converter: no run found" in res.stdout
