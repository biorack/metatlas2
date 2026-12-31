"""Tests for metatlas2.ingest.health (hourly ingest health check)."""

from __future__ import annotations

import os
import subprocess
import sys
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
    checks = health.default_freshness_checks("/m")
    names = [c.name for c in checks]
    assert {"jgi_converter", "egsb_converter", "untargeted_pipeline"} <= set(names)
    assert [c.rsync_module for c in checks if c.rsync_module] == ["jgi", "egsb"]
    logs = health.default_scron_logs("/m")
    assert "/m/untargeted_logs/lims_update_scron.log" in logs
    assert "/m/rsyncd/logs/rsyncd.dtn04.nersc.gov.log" in logs
    assert health.default_extra_patterns("/m") == {"/m/deploy_logs/update_prod.log": {"ERROR:": "deploy failed"}}
    by_name = {c.name: c for c in checks}
    for name in ("lims_file_sync (nightly)", "untargeted_pipeline"):
        assert by_name[name].run_start and by_name[name].run_failure == health.LOG_ERROR


# ---------------------------------------------------------------------------
# A failed last run (jobs that log "Successfully completed" after catching errors)
# ---------------------------------------------------------------------------


def _pipeline_run(path: Path, start: float, failed: bool) -> None:
    _log(path, (start, "Successfully started run_untargeted_pipeline.py"))
    if failed:
        with open(path, "a") as fh:
            fh.write(f"{_stamp(start)} | metatlas2.untargeted.pipeline | ERROR | ERROR: step Sync failed; continuing\n"
                     "Traceback (most recent call last):\n"
                     '  File "/app/metatlas2/shared_tools/lims.py", line 123, in get_table\n'
                     "labkey.exceptions.ServerContextError: 502: Server Error\n")
    _log(path, (start + 1, "Successfully completed run_untargeted_pipeline.py"))


def _pipeline_check(path: Path) -> health.FreshnessCheck:
    return health.FreshnessCheck("untargeted_pipeline", str(path), 5,
                                 "Successfully completed run_untargeted_pipeline.py",
                                 run_start="Successfully started run_untargeted_pipeline.py",
                                 run_failure=health.LOG_ERROR)


def test_last_run_failures_reads_only_the_newest_run(tmp_path):
    log = tmp_path / "untargeted_pipeline.log"
    _pipeline_run(log, NOW - 4 * 3600, failed=True)
    _pipeline_run(log, NOW - 2 * 3600, failed=False)
    assert health.last_run_failures(str(log), "Successfully started", health.LOG_ERROR) == (NOW - 2 * 3600, [], [])
    _pipeline_run(log, NOW - 60, failed=True)
    started, failures, exceptions = health.last_run_failures(str(log), "Successfully started", health.LOG_ERROR)
    assert started == NOW - 60
    assert len(failures) == 1 and "step Sync failed" in failures[0]
    assert exceptions == ["labkey.exceptions.ServerContextError: 502: Server Error"]
    assert health.last_run_failures(str(tmp_path / "missing.log"), "x", "y") is None


def test_failed_last_run_alerts_until_a_clean_run(tmp_path):
    _, scron, recipients = _setup(tmp_path)
    log = tmp_path / "untargeted_logs" / "untargeted_pipeline.log"
    _pipeline_run(log, NOW - 600, failed=True)
    checks = [_pipeline_check(log)]
    mailer = Mailer()
    _run(tmp_path, checks, scron, recipients, mailer)
    assert len(mailer.sent) == 1
    body = mailer.sent[0][1]
    assert "untargeted_pipeline: the last run" in body and "502: Server Error" in body
    _pipeline_run(log, NOW + 7200 - 600, failed=True)  # still failing: no new email within repeat_hours
    _run(tmp_path, checks, scron, recipients, mailer, now=NOW + 7200)
    assert len(mailer.sent) == 1
    _pipeline_run(log, NOW + 14400 - 600, failed=False)
    _run(tmp_path, checks, scron, recipients, mailer, now=NOW + 14400)
    assert len(mailer.sent) == 2 and "healthy again" in mailer.sent[1][0]


# ---------------------------------------------------------------------------
# Transfer from metabo-dtn (the dtn04 rsync daemon's log)
# ---------------------------------------------------------------------------


def _rsyncd(path: Path, *entries: tuple[float, int, str]) -> None:
    with open(path, "a") as fh:
        for epoch, pid, text in entries:
            fh.write(f"{datetime.fromtimestamp(epoch):%Y/%m/%d %H:%M:%S} [{pid}] {text}\n")


def _session(start: float, pid: int, module: str, ok: bool = True) -> list[tuple[float, int, str]]:
    end = ("sent 17 bytes  received 5218464 bytes  total size 7312099538801" if ok
           else "rsync error: received SIGINT, SIGTERM, or SIGHUP (code 20) at io.c(586) [receiver=3.2.7]")
    return [(start, pid, "connect from metabo-dtn.jgi.lbl.gov (128.3.96.195)"),
            (start, pid, f"rsync to {module}/ from msdata@metabo-dtn.jgi.lbl.gov (128.3.96.195)"),
            (start, pid, "receiving file list"), (start + 40, pid, end)]


def test_line_time_reads_both_timestamp_formats():
    assert health.line_time(f"{_stamp(NOW)} | metatlas2 | INFO | x") == NOW
    assert health.line_time(f"{datetime.fromtimestamp(NOW):%Y/%m/%d %H:%M:%S} [12] x") == NOW
    assert health.line_time("rsync error: no timestamp") is None


def test_last_rsync_transfer_counts_only_successful_sessions_per_module(tmp_path):
    log = tmp_path / "rsyncd.log"
    t = NOW - 3600
    _rsyncd(log, *_session(t, 100, "jgi"), *_session(t, 101, "egsb"),
            *_session(t + 300, 102, "jgi", ok=False),       # killed: not a transfer
            *_session(t + 600, 103, "jgi", ok=False),       # failed jgi session ...
            *_session(t + 900, 103, "egsb"),                # ... whose pid an egsb session reuses
            (t + 1000, 7, "sent 0 bytes  received 0 bytes  total size 0"))  # the daemon itself exiting
    assert health.last_rsync_transfer_time(str(log), "jgi") == t + 40
    assert health.last_rsync_transfer_time(str(log), "egsb") == t + 940
    assert health.last_rsync_transfer_time(str(log), "other") is None


def test_transfer_check_alerts_when_no_session_succeeds_for_2_hours(tmp_path):
    log = tmp_path / "rsyncd.log"
    _rsyncd(log, *_session(NOW - 3 * 3600, 100, "jgi"), *_session(NOW - 600, 101, "egsb"),
            *_session(NOW - 300, 102, "jgi", ok=False))
    checks = [c for c in health.default_freshness_checks(str(tmp_path)) if c.rsync_module]
    checks = [health.FreshnessCheck(c.name, str(log), c.max_age_hours, rsync_module=c.rsync_module)
              for c in checks]
    problems = health.check_freshness(checks, NOW)
    assert list(problems) == ["stale:transfer_jgi (metabo-dtn -> dtn04)"]
    assert "last ran 3.0 h ago" in problems["stale:transfer_jgi (metabo-dtn -> dtn04)"]
    missing = health.FreshnessCheck("t", str(tmp_path / "none.log"), 2, rsync_module="jgi")
    assert "no successful session found" in health.check_freshness([missing], NOW)["stale:t"]


# ---------------------------------------------------------------------------
# update_prod.sh (deploy) failures
# ---------------------------------------------------------------------------


def test_update_prod_error_lines_alert_only_for_the_deploy_log(tmp_path):
    checks, scron, recipients = _setup(tmp_path)
    deploy_log = tmp_path / "deploy_logs" / "update_prod.log"
    deploy_log.parent.mkdir()
    deploy_log.write_text("")
    extra = {str(deploy_log): {"ERROR:": "deploy failed"}}
    mailer = Mailer()

    def run(now):
        return health.run_health_check(str(tmp_path / "state"), str(recipients), checks,
                                       [str(scron), str(deploy_log)], now=now, mailer=mailer,
                                       disabled_check=lambda: {}, extra_patterns=extra)

    run(NOW)  # first sight: offsets recorded
    with open(deploy_log, "a") as fh:
        fh.write(f"{_stamp(NOW)} ERROR: could not pull ghcr.io/biorack/metatlas2:latest. Not updating the checkout.\n")
    with open(scron, "a") as fh:
        fh.write("2026-12-21 12:00:00 ERROR: not a deploy log, not reported\n")
    run(NOW + 60)
    [(_, body, _)] = mailer.sent
    assert "1 new 'deploy failed' line(s)" in body and "could not pull" in body
    assert "not a deploy log" not in body


def _waiting(path: Path, sha: str, start: float, end: float) -> None:
    with open(path, "a") as fh:
        t = start
        while t <= end:
            fh.write(f"{_stamp(t)} Image ghcr.io/biorack/metatlas2:sha-{sha} is not available yet "
                     "(CI still building?). Will retry.\n")
            t += 600


def test_deploy_waiting_for_an_image_over_the_limit_is_a_problem(tmp_path):
    log = tmp_path / "update_prod.log"
    log.write_text(f"{_stamp(NOW - 5 * 3600)} Deployed 8ac577a (Merge pull request #132); was 354ae3f.\n")
    _waiting(log, "99ca3ae", NOW - 3 * 3600, NOW)
    [(key, msg)] = health.check_deploy_waiting(str(log), NOW, 2).items()
    assert key == "stale:update_prod" and "waited 3.0 h" in msg and "sha-99ca3ae" in msg
    assert health.check_deploy_waiting(str(log), NOW, 4) == {}


def test_deploy_waiting_resets_on_deploy_or_a_newer_commit(tmp_path):
    log = tmp_path / "update_prod.log"
    _waiting(log, "aaaaaaa", NOW - 5 * 3600, NOW - 4 * 3600)
    with open(log, "a") as fh:
        fh.write(f"{_stamp(NOW - 4 * 3600 + 60)} Deployed aaaaaaa (x); was 1234567.\n")
    assert health.check_deploy_waiting(str(log), NOW, 2) == {}
    _waiting(log, "bbbbbbb", NOW - 3 * 3600, NOW - 2.5 * 3600)  # CI failed for bbbbbbb ...
    _waiting(log, "ccccccc", NOW - 1800, NOW)                    # ... and a newer merge is building
    assert health.check_deploy_waiting(str(log), NOW, 2) == {}
    assert health.check_deploy_waiting(str(tmp_path / "missing.log"), NOW, 2) == {}


def test_stuck_deploy_is_emailed(tmp_path):
    checks, scron, recipients = _setup(tmp_path)
    log = tmp_path / "update_prod.log"
    _waiting(log, "99ca3ae", NOW - 3 * 3600, NOW)
    mailer = Mailer()
    _run(tmp_path, checks, scron, recipients, mailer, deploy_log=str(log))
    [(subject, body, _)] = mailer.sent
    assert subject == "metatlas2 ingest health: 1 problem(s)" and "update_prod: has waited" in body


def test_shell_wrapper_ignores_code_in_the_working_directory(tmp_path):
    """Run from inside another checkout, the wrapper still imports its own metatlas2."""
    shadow = tmp_path / "cwd" / "metatlas2" / "ingest"
    shadow.mkdir(parents=True)
    (shadow.parent / "__init__.py").write_text("")
    (shadow / "__init__.py").write_text("")
    (shadow / "health.py").write_text('print("SHADOWED")\n')
    env = {**os.environ, "METATLAS2_HOST_PYTHON": sys.executable}  # PYTHONSAFEPATH needs Python 3.11+
    res = subprocess.run(
        [str(REPO / "scripts" / "ingest" / "check_ingest_health.sh"), "--dry_run",
         "--m2650_dir", str(tmp_path), "--state_dir", str(tmp_path / "state")],
        capture_output=True, text=True, env=env, cwd=tmp_path / "cwd", check=False)
    assert "SHADOWED" not in res.stdout and "PROBLEM jgi_converter" in res.stdout


def test_shell_wrapper_runs_module_on_host_python(tmp_path):
    """scripts/ingest/check_ingest_health.sh runs the module from its own checkout (dry run, no mail)."""
    env = {**os.environ, "METATLAS2_HOST_PYTHON": os.environ.get("PYTHON", "python3")}
    res = subprocess.run(
        [str(REPO / "scripts" / "ingest" / "check_ingest_health.sh"), "--dry_run",
         "--m2650_dir", str(tmp_path), "--state_dir", str(tmp_path / "state")],
        capture_output=True, text=True, env=env, check=False)
    assert res.returncode == 1  # every job is "stale" in an empty log dir
    assert "PROBLEM jgi_converter: no run found" in res.stdout
