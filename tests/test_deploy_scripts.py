"""Tests for scripts/deploy/update_prod.sh (a throwaway git origin and a fake shifterimg)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
UPDATE_PROD = REPO / "scripts" / "deploy" / "update_prod.sh"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _git(cwd: Path, *args: str, env: dict) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def deploy(tmp_path):
    """A bare origin with one commit on main, a production clone of it and a fake shifterimg."""
    env = {**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"}
    origin, work, prod = tmp_path / "origin.git", tmp_path / "work", tmp_path / "prod"
    _git(tmp_path, "init", "--quiet", "--bare", str(origin), env=env)
    _git(tmp_path, "symbolic-ref", "HEAD", "refs/heads/main", env={**env, "GIT_DIR": str(origin)})
    _git(tmp_path, "clone", "--quiet", str(origin), str(work), env=env)
    _git(work, "checkout", "--quiet", "-b", "main", env=env)
    (work / "a.txt").write_text("1\n")
    _git(work, "add", "a.txt", env=env)
    _git(work, "commit", "--quiet", "-m", "first", env=env)
    _git(work, "push", "--quiet", "origin", "main", env=env)
    _git(tmp_path, "clone", "--quiet", "--branch", "main", str(origin), str(prod), env=env)

    calls = tmp_path / "shifterimg_calls"
    fake = tmp_path / "fake_shifterimg"
    # Like shifterimg: exit 0 but print "status: FAILURE" for an image it cannot pull.
    fake.write_text('#!/bin/bash\necho "$*" >> "$CALLS"\n'
                    'if [[ -n "${FAIL_MATCH:-}" && "$2" == *"$FAIL_MATCH"* ]]; then\n'
                    '  echo "2026-12-21T00:00:00 Pulling Image: $2, status: FAILURE"; exit 0\nfi\n'
                    'echo "2026-12-21T00:00:00 Pulling Image: $2, status: READY"\n')
    fake.chmod(0o755)
    env.update(METATLAS2_PROD_DIR=str(prod), SHIFTERIMG=str(fake), CALLS=str(calls),
               METATLAS2_IMAGE_REPO="ghcr.io/biorack/metatlas2")

    class D:
        pass

    d = D()
    d.env, d.work, d.prod, d.calls = env, work, prod, calls

    def push_commit(msg="second"):
        (work / "a.txt").write_text((work / "a.txt").read_text() + msg + "\n")
        _git(work, "commit", "--quiet", "-am", msg, env=env)
        _git(work, "push", "--quiet", "origin", "main", env=env)
        return _git(work, "rev-parse", "HEAD", env=env)

    def run(*args, **extra_env):
        return subprocess.run(["bash", str(UPDATE_PROD), *args], env={**env, **extra_env},
                              capture_output=True, text=True)

    d.push_commit = push_commit
    d.run = run
    d.head = lambda: _git(prod, "rev-parse", "HEAD", env=env)
    d.pulls = lambda: calls.read_text().splitlines() if calls.exists() else []
    return d


def test_update_prod_up_to_date_is_silent_and_pulls_nothing(deploy):
    res = deploy.run()
    assert res.returncode == 0, res.stderr
    assert res.stdout == "" and deploy.pulls() == []


def test_update_prod_waits_for_the_ci_image(deploy):
    before = deploy.head()
    target = deploy.push_commit()
    res = deploy.run(FAIL_MATCH=":sha-")
    assert res.returncode == 0, res.stderr
    assert "not available yet" in res.stdout
    assert deploy.head() == before
    assert deploy.pulls() == [f"pull docker:ghcr.io/biorack/metatlas2:sha-{target[:7]}"]


def test_update_prod_deploys_once_the_image_exists(deploy):
    before = deploy.head()
    target = deploy.push_commit("fix the thing")
    res = deploy.run()
    assert res.returncode == 0, res.stderr
    assert deploy.head() == target
    assert f"Deployed {target[:7]} (fix the thing); was {before[:7]}." in res.stdout
    assert deploy.pulls() == [f"pull docker:ghcr.io/biorack/metatlas2:sha-{target[:7]}",
                              "pull docker:ghcr.io/biorack/metatlas2:latest"]
    # The next run has nothing to do.
    assert deploy.run().stdout == ""


def test_update_prod_latest_pull_failure_keeps_checkout(deploy):
    before = deploy.head()
    deploy.push_commit()
    res = deploy.run(FAIL_MATCH=":latest")
    assert res.returncode == 1
    assert "could not pull" in res.stdout
    assert deploy.head() == before


def test_update_prod_dry_run_changes_nothing(deploy):
    before = deploy.head()
    target = deploy.push_commit()
    res = deploy.run("--dry_run")
    assert res.returncode == 0, res.stderr
    assert f"would deploy {before[:7]} -> {target[:7]}" in res.stdout
    assert deploy.head() == before and deploy.pulls() == []


def test_update_prod_refuses_dirty_or_diverged_checkout(deploy):
    (deploy.prod / "a.txt").write_text("local edit\n")
    deploy.push_commit()
    res = deploy.run()
    assert res.returncode == 1 and "local changes" in res.stdout and deploy.pulls() == []

    _git(deploy.prod, "commit", "--quiet", "-am", "hotfix on prod", env=deploy.env)
    res = deploy.run()
    assert res.returncode == 1 and "not a fast-forward" in res.stdout and deploy.pulls() == []


def test_update_prod_logs_an_error_line_when_any_command_fails(deploy, tmp_path):
    """The health check alerts on "ERROR:" lines, so a failing git command must leave one."""
    _git(deploy.prod, "remote", "set-url", "origin", str(tmp_path / "gone.git"), env=deploy.env)
    res = deploy.run(METATLAS2_FETCH_RETRY_SECONDS="0")
    assert res.returncode != 0
    [line] = [x for x in res.stdout.splitlines() if "ERROR:" in x]
    assert 'update_prod.sh stopped: "git fetch' in line and "failed (exit" in line

    res = deploy.run(METATLAS2_PROD_DIR=str(tmp_path / "missing"))
    assert res.returncode != 0 and "ERROR: update_prod.sh stopped" in res.stdout


# ---------------------------------------------------------------------------
# scripts/deploy/msdata.scrontab
# ---------------------------------------------------------------------------
SCRONTAB = REPO / "scripts" / "deploy" / "msdata.scrontab"
PROD = "/global/common/software/m2650/metatlas2"


def _scron_jobs() -> list[dict]:
    jobs, opts = [], []
    for line in SCRONTAB.read_text().splitlines():
        if line.startswith("#SCRON"):
            opts.append(line[len("#SCRON"):].strip())
        elif line.strip() and not line.startswith("#"):
            jobs.append({"opts": opts, "line": line})
            opts = []
    return jobs


def _opt(job: dict, *names: str) -> str | None:
    for o in job["opts"]:
        for n in names:
            if o.startswith(n + " ") or o.startswith(n + "="):
                return o[len(n) + 1:].strip()
    return None


def test_msdata_scrontab_entries_are_complete_and_within_cron_qos():
    jobs = _scron_jobs()
    names = [_opt(j, "--job-name", "-J") for j in jobs]
    assert len(jobs) == 15 and None not in names and len(set(names)) == len(names)
    for j in jobs:
        assert _opt(j, "-q") == "cron" and _opt(j, "-A") == "m2650", j
        assert "--open-mode=append" in j["opts"] and _opt(j, "-o"), j
        hours, minutes, _ = (int(x) for x in _opt(j, "-t").split(":"))
        assert hours * 60 + minutes <= 24 * 60, j  # cron QOS: MaxWall 1 day
        assert int(_opt(j, "-c") or 1) <= 2, j       # cron QOS: MaxTRES cpu=2
        assert len(j["line"].split()) > 5, j


def test_msdata_scrontab_runs_only_prod_clone_files_that_exist():
    import re
    for j in _scron_jobs():
        assert "/global/cfs/cdirs/metatlas/tools/metatlas2" not in j["line"], j["line"]
        for path in re.findall(re.escape(PROD) + r"/(\S+)", j["line"]):
            local = REPO / path
            assert local.is_file(), path
            if local.suffix == ".sh":
                assert os.access(local, os.X_OK), f"{path} is not executable"


def test_health_check_watches_every_scron_log_it_names():
    from metatlas2.ingest import health

    # The rsync daemon on dtn04 writes its own log; every other watched log is a scron -o file.
    outputs = {_opt(j, "-o") for j in _scron_jobs()} | {health.default_rsyncd_log()}
    assert set(health.default_scron_logs()) <= outputs
    assert set(health.default_extra_patterns()) <= outputs
    assert health.default_deploy_log() in outputs
    # Every freshness check reads a log one of the jobs writes (directly or via the job's own log).
    for check in health.default_freshness_checks():
        assert Path(check.path).parent.as_posix() in {Path(o).parent.as_posix() for o in outputs}, check


# ---------------------------------------------------------------------------
# scripts/deploy/check_prod.sh
# ---------------------------------------------------------------------------
CHECK_PROD = REPO / "scripts" / "deploy" / "check_prod.sh"


def test_check_prod_is_valid_bash_and_executable():
    assert os.access(CHECK_PROD, os.X_OK)
    subprocess.run(["bash", "-n", str(CHECK_PROD)], check=True)


def test_check_prod_and_docs_run_only_untargeted_step_1():
    """The read-only Step 1 check skips every other step; keep the list in step with STEP_NAMES."""
    import re
    from metatlas2.untargeted.config import STEP_NAMES

    expected = ",".join(s for s in STEP_NAMES if s != "Sync")
    for path in (CHECK_PROD, REPO / "docs" / "production_checks.md"):
        skips = re.findall(r"--skip_steps (\S+)", path.read_text())
        assert skips and all(s == expected for s in skips), (path, skips)
