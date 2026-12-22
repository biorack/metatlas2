"""Tests for scripts/ingest/sync_to_aws.sh with a fake aws CLI."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "ingest" / "sync_to_aws.sh"
TS = re.compile(r"^[A-Z][a-z]{2} [ 0-9]\d \d{2}:\d{2}:\d{2} ")


def _run(tmp_path: Path, *args: str):
    calls = tmp_path / "aws_calls"
    fake = tmp_path / "fake_aws"
    # One line per call with the arguments joined by '|', then an aws-like upload line.
    fake.write_text('#!/bin/bash\n(IFS="|"; echo "$*") >> "$CALLS"\n'
                    'echo "upload: ${@: -2:1}/x.raw to ${@: -1}/x.raw"\n')
    fake.chmod(0o755)
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    env = {**os.environ, "AWS_CLI": str(fake), "CALLS": str(calls), "RAW_DATA_DIR": str(tmp_path / "raw"),
           "S3_RAW_DATA": "s3://bucket/raw_data", "AWS_SYNC_LOG_DIR": str(logs)}
    res = subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True)
    lines = calls.read_text().splitlines() if calls.exists() else []
    return res, [line.split("|") for line in lines], logs


def _tree(tmp_path: Path) -> Path:
    sub = tmp_path / "raw" / "egsb"
    for rel in ("P1/a.raw", "P1/Other/BadInj/b.raw", "P2 with space/c.raw"):
        (sub / rel).parent.mkdir(parents=True, exist_ok=True)
        (sub / rel).write_text("x")
    return sub


PROJECT_FILTERS = ["s3", "sync", "--storage-class", "GLACIER", "--color", "off", "--no-progress",
                   "--exclude", "*", "--include", "*.raw", "--include", "other/*", "--include", "*/other/*"]


def _check_per_project(sub: Path, calls, logs: Path, header: str):
    roots = [(c[-2], c[-1]) for c in calls]  # newest (last-sorting) project first
    assert roots == [(str(sub / "P2 with space"), "s3://bucket/raw_data/egsb/P2 with space"),
                     (str(sub / "P1"), "s3://bucket/raw_data/egsb/P1")]
    assert all(c[:-2] == PROJECT_FILTERS for c in calls)
    logged = (logs / "egsb.log").read_text().splitlines()
    assert all(TS.match(line) for line in logged)
    assert header in logged[0]
    assert sum("upload:" in line for line in logged) == 2


def test_full_sync_runs_per_project(tmp_path):
    sub = _tree(tmp_path)
    res, calls, logs = _run(tmp_path, "egsb")
    assert res.returncode == 0, res.stderr
    _check_per_project(sub, calls, logs, "Full sync of 2 project(s)")


def test_incremental_sync_runs_per_changed_project(tmp_path):
    sub = _tree(tmp_path)
    res, calls, logs = _run(tmp_path, "egsb", "--changed_days", "2")
    assert res.returncode == 0, res.stderr
    _check_per_project(sub, calls, logs, "Incremental sync of 2 project(s) changed in the last 2 day(s)")


def test_incremental_sync_with_nothing_changed_is_silent(tmp_path):
    (tmp_path / "raw" / "jgi").mkdir(parents=True)
    res, calls, logs = _run(tmp_path, "jgi", "--changed_days", "2")
    assert res.returncode == 0, res.stderr
    assert calls == [] and (logs / "jgi.log").read_text() == ""


def test_bad_arguments_are_rejected(tmp_path):
    for args in ((), ("other",), ("jgi", "--changed_days"), ("jgi", "--changed_days", "0"),
                 ("jgi", "--changed_days", "x"), ("jgi", "--days", "2")):
        res, calls, _ = _run(tmp_path, *args)
        assert res.returncode == 128 and "Usage" in res.stderr and calls == []
