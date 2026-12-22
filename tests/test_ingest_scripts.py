"""Tests for the shell scripts in scripts/ingest (run with fake external commands)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SYNC = REPO / "scripts" / "ingest" / "file_transfer_sync.sh"

# rsync arguments of the legacy ~/bin/sync.sh on metabo-dtn (before src/dest), except that the
# opt-out file now matches both names the pipeline accepts, in any case (legacy: NO_UNTARGETED.TXT only).
OPT_OUT_INCLUDES = [
    "--include=[Nn][Oo]_[Uu][Nn][Tt][Aa][Rr][Gg][Ee][Tt][Ee][Dd].[Tt][Xx][Tt]",
    "--include=[Nn][Oo][Uu][Nn][Tt][Aa][Rr][Gg][Ee][Tt][Ee][Dd].[Tt][Xx][Tt]",
]
LEGACY_RSYNC_ARGS = [
    "--archive", "--no-perms", "--no-group", "--chmod=ugo=rwX", "--prune-empty-dirs",
    "--exclude=$RECYCLE.BIN/", "--exclude=filechecks/", "--exclude=Robo_copy_test/",
    "--include=*/[Oo]ther/***", "--exclude=*/*/", "--include=*/", "--include=*.raw",
    *OPT_OUT_INCLUDES, "--exclude=*",
]

pytestmark = pytest.mark.skipif(not (shutil.which("flock") and shutil.which("stdbuf")),
                                reason="needs flock and stdbuf")


def _fake_rsync(tmp_path: Path) -> Path:
    fake = tmp_path / "fake_rsync"
    fake.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$ARGS_OUT"\necho "sent 10 bytes"\necho "oops" >&2\n')
    fake.chmod(0o755)
    return fake


def test_file_transfer_sync_matches_legacy_rsync_call(tmp_path):
    args_out = tmp_path / "args.txt"
    env = {**os.environ, "HOME": str(tmp_path), "RSYNC": str(_fake_rsync(tmp_path)), "ARGS_OUT": str(args_out),
           "NETAPP_MOUNT": "/mnt/netapp"}
    res = subprocess.run(["bash", str(SYNC), "jgi"], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    args = args_out.read_text().splitlines()
    assert args[:len(LEGACY_RSYNC_ARGS)] == LEGACY_RSYNC_ARGS
    assert args[len(LEGACY_RSYNC_ARGS):] == [
        f"--password-file={tmp_path}/msdata_pw",
        f"--log-file={tmp_path}/logs/jgi.log",
        "/mnt/netapp/jgi/",
        "rsync://msdata@dtn04.nersc.gov:39653/jgi/",
    ]
    lines = (tmp_path / "logs" / "jgi.error.log").read_text().splitlines()
    assert len(lines) == 2
    assert all(re.match(r"^[A-Z][a-z]{2} [ 0-9]\d \d{2}:\d{2}:\d{2} ", line) for line in lines)
    assert lines[0].endswith("sent 10 bytes") and lines[1].endswith("oops")


def test_file_transfer_sync_rejects_bad_volume(tmp_path):
    res = subprocess.run(["bash", str(SYNC), "other"], capture_output=True, text=True,
                         env={**os.environ, "HOME": str(tmp_path)})
    assert res.returncode == 128 and "Usage" in res.stderr


@pytest.mark.skipif(shutil.which("rsync") is None, reason="needs rsync")
def test_file_transfer_sync_filters_with_real_rsync(tmp_path):
    """Run the script's filter list through real rsync on a local tree (no daemon)."""
    src = tmp_path / "netapp" / "jgi"
    proj = src / "20260101_JGI_AB_1_Test_final_IQX_C18_USDAY1"
    for rel in ("a.raw", "a.txt", "NO_UNTARGETED.TXT", "Other/notes.xlsx", "deep/b.raw"):
        (proj / rel).parent.mkdir(parents=True, exist_ok=True)
        (proj / rel).write_text("x")
    other = src / "20260102_JGI_AB_2_Test_final_IQX_C18_USDAY2"
    other.mkdir(parents=True)
    (other / "nountargeted.txt").write_text("")
    (other / "No_Untargeted.txt").write_text("")
    (other / "c.raw").write_text("x")
    dest = tmp_path / "dest"
    dest.mkdir()
    # Stand-in rsync: keep the script's filter options, then copy locally (drop daemon-only options).
    wrapper = tmp_path / "local_rsync"
    wrapper.write_text(
        "#!/bin/bash\nargs=()\nfor a in \"$@\"; do case \"$a\" in --password-file=*|rsync://*) ;; "
        "*) args+=(\"$a\") ;; esac; done\n"
        f"exec rsync \"${{args[@]}}\" {dest}/\n")
    wrapper.chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "RSYNC": str(wrapper), "NETAPP_MOUNT": str(tmp_path / "netapp")}
    res = subprocess.run(["bash", str(SYNC), "jgi"], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    copied = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    assert copied == sorted([
        f"{proj.name}/a.raw", f"{proj.name}/NO_UNTARGETED.TXT", f"{proj.name}/Other/notes.xlsx",
        f"{other.name}/c.raw", f"{other.name}/nountargeted.txt", f"{other.name}/No_Untargeted.txt",
    ])
