"""Tests for metatlas2.progress.run_progress (the 'metatlas2.sh progress' command)."""

from __future__ import annotations

import fcntl
import json
import stat
from pathlib import Path

import pytest
from test_progress_sheet import ANALYSES, PROJECT, FakeBackend

from metatlas2.progress import run_progress as rp
from metatlas2.progress.events import DONE, record


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeBackend:
    backend = FakeBackend()
    monkeypatch.setattr(rp, "_open_spreadsheet", lambda spreadsheet_id=None: object())
    monkeypatch.setattr(rp, "GspreadBackend", lambda spreadsheet: backend)
    return backend


def _state(progress_dir: Path) -> dict:
    return json.loads((progress_dir / "state.json").read_text())


def test_sync_dry_run_then_real(fake: FakeBackend, _progress_events_in_tmp: Path,
                                capsys: pytest.CaptureFixture) -> None:
    record("untargeted", PROJECT, "discovered", DONE)
    record("targeted", PROJECT, "setup", DONE, rta=0, tga=0, analyses=ANALYSES)

    assert rp.main(["sync", "--dry-run"]) == 0
    assert fake.records("Targeted") == [] and not (_progress_events_in_tmp / "state.json").exists()
    assert "Dry run" in capsys.readouterr().out

    assert rp.main(["sync"]) == 0
    assert "2 new event(s)" in capsys.readouterr().out
    assert len(fake.records("Targeted")) == 2 and len(fake.records("Projects")) == 1
    assert sum(len(v) for v in _state(_progress_events_in_tmp)["processed"].values()) == 2

    assert rp.main(["sync"]) == 0
    assert "0 new event(s); no changes" in capsys.readouterr().out


def test_type_change_in_sheet_is_recorded_once(fake: FakeBackend, _progress_events_in_tmp: Path,
                                               capsys: pytest.CaptureFixture) -> None:
    record("targeted", PROJECT, "setup", DONE, rta=0, tga=0, analyses=ANALYSES)
    rp.main(["sync"])
    fake.set_cell("Targeted", {"Polarity": "NEG"}, "Type", "custom")
    rp.main(["sync"])
    assert "reclassified (Type changed in sheet)" in capsys.readouterr().out
    assert [r["Polarity"] for r in fake.records("Custom")] == ["NEG"]
    reclassify = [json.loads(p.read_text()) for p in (_progress_events_in_tmp / "events").glob("*/*/*.json")]
    reclassify = [e for e in reclassify if e["step"] == "reclassify"]
    assert len(reclassify) == 1 and reclassify[0]["source"] == "sheet"
    assert reclassify[0]["scope"]["type"] == "custom"
    rp.main(["sync"])
    assert "0 new event(s); no changes" in capsys.readouterr().out


def test_set_type_and_show(fake: FakeBackend, capsys: pytest.CaptureFixture) -> None:
    record("targeted", PROJECT, "setup", DONE, rta=0, tga=0, analyses=ANALYSES)
    record("targeted", PROJECT, "curation", DONE, rta=0, tga=0, polarity="NEG", atlas="EMA", detail="10/10")
    rp.main(["sync"])
    assert rp.main(["set-type", "custom", "--project", PROJECT, "--rta", "0", "--tga", "0"]) == 0
    rp.main(["sync"])
    assert fake.records("Targeted") == [] and len(fake.records("Custom")) == 2
    capsys.readouterr()
    assert rp.main(["show", PROJECT]) == 0
    out = capsys.readouterr().out
    assert "curation" in out and "10/10" in out and "reclassify" in out
    assert rp.main(["show", "nothing_here"]) == 1
    with pytest.raises(SystemExit):
        rp.main(["set-type", "custom", "--project", PROJECT, "--rta", "0", "--tga", "0", "--polarity", "NEG"])


def test_sync_skips_when_locked(fake: FakeBackend, _progress_events_in_tmp: Path,
                                capsys: pytest.CaptureFixture) -> None:
    with open(_progress_events_in_tmp / "sync.lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert rp.main(["sync"]) == 0
    assert "Another progress sync is running" in capsys.readouterr().out


def test_first_sync_creates_a_shared_folder(fake: FakeBackend, tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "data" / "progress"
    monkeypatch.setenv("METATLAS2_PROGRESS_DIR", str(root))
    assert rp.main(["sync"]) == 0
    assert stat.S_IMODE(root.stat().st_mode) == 0o2775
    assert stat.S_IMODE((root / "sync.lock").stat().st_mode) == 0o664
    assert stat.S_IMODE((root / "state.json").stat().st_mode) == 0o664


def test_sync_all_rewrites_deleted_rows(fake: FakeBackend) -> None:
    record("untargeted", PROJECT, "discovered", DONE)
    rp.main(["sync"])
    fake.delete_where("Untargeted", Project=PROJECT)
    rp.main(["sync"])
    assert fake.records("Untargeted") == []
    rp.main(["sync", "--all"])
    assert [(r["Project"], r["Polarity"]) for r in fake.records("Untargeted")] == [(PROJECT, "NEG"),
                                                                                   (PROJECT, "POS")]
