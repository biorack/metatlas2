"""Tests for scripts/maintenance/backup_meta_atlas_db.sh and scripts/ingest/weekly_reports.sh."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKUP = REPO / "scripts" / "maintenance" / "backup_meta_atlas_db.sh"
WEEKLY = REPO / "scripts" / "ingest" / "weekly_reports.sh"


def _backup(tmp_path: Path, *args: str, content: str = "db v1", fail: bool = False):
    fake = tmp_path / "fake_mysqldump"
    fake.write_text('#!/bin/bash\necho "$*" > "$ARGS_OUT"\nprintf "%s" "$DUMP_CONTENT"\n'
                    '[[ -z "${DUMP_FAIL:-}" ]]\n')
    fake.chmod(0o755)
    backups = tmp_path / "backups"
    backups.mkdir(exist_ok=True)
    env = {**os.environ, "MYSQLDUMP": str(fake), "BACKUP_DIR": str(backups), "DUMP_CONTENT": content,
           "ARGS_OUT": str(tmp_path / "args")}
    if fail:
        env["DUMP_FAIL"] = "1"
    res = subprocess.run(["bash", str(BACKUP), *args], env=env, capture_output=True, text=True)
    return res, backups


def _files(d: Path) -> list[str]:
    return sorted(p.name for p in d.iterdir())


def test_backup_writes_then_dedupes_identical_dump(tmp_path):
    res, backups = _backup(tmp_path)
    assert res.returncode == 0, res.stderr
    first = _files(backups)
    assert len(first) == 1 and first[0].startswith("meta_atlas.") and first[0].endswith(".sql.gz")
    args = (tmp_path / "args").read_text().split()
    assert args == ["-u", "meta_atlas_admin", "-h", "nerscdb04.nersc.gov", "meta_atlas",
                    "--no-tablespaces", "--skip-dump-date"]
    assert subprocess.run(["gzip", "-dc", str(backups / first[0])], capture_output=True,
                          text=True).stdout == "db v1"

    res, _ = _backup(tmp_path)  # same content -> discarded
    assert "unchanged since" in res.stdout and _files(backups) == first

    os.utime(backups / first[0], None)
    (backups / first[0]).rename(backups / "meta_atlas.2026-01-01.000000.sql.gz")
    res, _ = _backup(tmp_path, content="db v2")  # changed -> kept
    assert "Wrote" in res.stdout and len(_files(backups)) == 2


def test_backup_failure_leaves_no_partial(tmp_path):
    res, backups = _backup(tmp_path, fail=True)
    assert res.returncode == 1 and "mysqldump of meta_atlas failed" in res.stdout
    assert _files(backups) == []


def test_backup_retention_reports_then_prunes(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    # Weekly dumps 2026-01..2026-12 (4 per month) plus an unrelated file.
    names = [f"meta_atlas.2026-{m:02d}-{d:02d}.000000.sql.gz" for m in range(1, 13) for d in (1, 8, 15, 22)]
    for n in names:
        (backups / n).write_text(n)
    (backups / "mysql_backup.log").write_text("")
    newest4 = sorted(names)[-4:]
    monthly = [f"meta_atlas.2026-{m:02d}-22.000000.sql.gz" for m in range(7, 13)]
    expect_kept = sorted(set(newest4) | set(monthly))

    res, _ = _backup(tmp_path, "--no_dump")
    assert res.returncode == 0, res.stderr
    assert f"{len(expect_kept)} dump(s) kept, {len(names) - len(expect_kept)} to delete" in res.stdout
    assert len(_files(backups)) == len(names) + 1  # report only

    res, _ = _backup(tmp_path, "--no_dump", "--prune")
    assert res.returncode == 0, res.stderr
    assert _files(backups) == sorted(expect_kept + ["mysql_backup.log"])


def test_weekly_reports_runs_all_and_reports_failures(tmp_path):
    scripts = tmp_path / "scripts"
    calls = tmp_path / "calls"
    for rel in ("ingest/email_aws_report.sh", "ingest/email_conversion_report.sh",
                "untargeted/email_untargeted_project_report.sh"):
        f = scripts / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        # The conversion report fails for egsb; the others succeed.
        f.write_text(f'#!/bin/bash\necho "{f.name} $*" >> "$CALLS"\n'
                     '[[ "$0" != *conversion* || "$1" != egsb ]]\n')
        f.chmod(0o755)
    env = {**os.environ, "WEEKLY_REPORTS_SCRIPTS_DIR": str(scripts), "CALLS": str(calls)}
    res = subprocess.run(["bash", str(WEEKLY)], env=env, capture_output=True, text=True)
    assert res.returncode == 1
    assert calls.read_text().splitlines() == [
        "email_aws_report.sh jgi 7", "email_aws_report.sh egsb 7",
        "email_conversion_report.sh jgi 7", "email_conversion_report.sh egsb 7",
        "email_untargeted_project_report.sh 7 jgi", "email_untargeted_project_report.sh 7 eb",
    ]
    assert "1 of 6 reports failed" in res.stdout and "email_conversion_report.sh egsb 7" in res.stdout

    res = subprocess.run(["bash", str(WEEKLY), "x"], env=env, capture_output=True, text=True)
    assert res.returncode == 128
