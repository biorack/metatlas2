"""Tests for metatlas2.progress.events: recording checkpoints as event files."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from metatlas2.progress import events
from metatlas2.progress.events import DONE, FAILED, IN_PROGRESS, NA, read_event, record, step


def _events(progress_dir: Path) -> list[dict]:
    files = sorted((progress_dir / "events").glob("*/*/*.json"))
    return [json.loads(p.read_text()) for p in files]


def test_record_writes_one_event_file(_progress_events_in_tmp: Path) -> None:
    path = record("targeted", "proj_A", "curation", DONE, detail="12/12 compounds", rta=0, tga=np.int64(1),
                  polarity="NEG", atlas=None)
    assert path is not None and path.parent.parent.parent == _progress_events_in_tmp / "events"
    event = json.loads(path.read_text())
    assert event["workflow"] == "targeted" and event["unit"] == "proj_A"
    assert event["step"] == "curation" and event["status"] == DONE
    assert event["scope"] == {"rta": 0, "tga": 1, "polarity": "NEG"}  # None dropped, numpy converted
    assert event["detail"] == "12/12 compounds"
    assert event["ts"].endswith("Z") and event["user"] and event["source"] == "live"
    assert read_event(path) == event


def test_record_off_switch_and_portable_mode(monkeypatch: pytest.MonkeyPatch, _progress_events_in_tmp: Path) -> None:
    monkeypatch.setenv("METATLAS2_PROGRESS", "off")
    assert record("untargeted", "p", "mzmine", DONE, polarity="POS") is None
    monkeypatch.delenv("METATLAS2_PROGRESS")

    monkeypatch.setenv("METATLAS2_PORTABLE", "true")
    monkeypatch.delenv("METATLAS2_PROGRESS_DIR")
    monkeypatch.setenv("METATLAS_DATA_DIR", str(_progress_events_in_tmp / "data"))
    assert record("untargeted", "p", "mzmine", DONE) is None
    assert not (_progress_events_in_tmp / "data").exists()

    monkeypatch.setenv("METATLAS2_PROGRESS_DIR", str(_progress_events_in_tmp))
    assert record("untargeted", "p", "mzmine", DONE) is not None


def test_record_never_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")
    monkeypatch.setenv("METATLAS2_PROGRESS_DIR", str(blocker))
    assert record("targeted", "p", "setup", DONE, rta=0, tga=0) is None
    assert record("targeted", "p", "setup", "started") is None  # invalid status
    assert record("nope", "p", "setup", DONE) is None  # invalid workflow
    assert record("targeted", "", "setup", DONE) is None  # empty unit


def test_record_once(_progress_events_in_tmp: Path) -> None:
    assert record("untargeted", "p", "upload", NA, once=True, detail="too few features") is not None
    assert record("untargeted", "p", "upload", NA, once=True, detail="too few features") is None
    assert record("untargeted", "p", "upload", NA, once=True, detail="different") is not None
    assert len(_events(_progress_events_in_tmp)) == 2


def test_step_records_start_and_done(_progress_events_in_tmp: Path) -> None:
    with step("targeted", "p", "summary", rta=0, tga=0) as s:
        s.detail = "4 files"
        s.link = "https://drive/x"
    statuses = [(e["status"], e["detail"], e["link"]) for e in _events(_progress_events_in_tmp)]
    assert statuses == [(IN_PROGRESS, None, None), (DONE, "4 files", "https://drive/x")]


def test_step_records_failure_and_reraises(_progress_events_in_tmp: Path) -> None:
    with pytest.raises(KeyError):
        with step("standards", "run1", "rt_alignment"):
            raise KeyError("missing column")
    last = _events(_progress_events_in_tmp)[-1]
    assert last["status"] == FAILED and last["detail"].startswith("KeyError")


def test_step_status_override_and_skip(_progress_events_in_tmp: Path) -> None:
    with step("targeted", "p", "rt_alignment", rta=0, tga=0) as s:
        s.status = NA
    with step("targeted", "p", "curation", rta=0, tga=0, polarity="NEG", atlas="EMA") as s:
        s.skip_final = True
    assert [e["status"] for e in _events(_progress_events_in_tmp)] == [IN_PROGRESS, NA, IN_PROGRESS]


def test_read_event_rejects_invalid(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert read_event(bad) is None
    bad.write_text(json.dumps({"workflow": "targeted", "unit": "p", "step": "x", "status": "started"}))
    assert read_event(bad) is None
    assert read_event(tmp_path / "missing.json") is None


def test_warning_logged_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls = []
    monkeypatch.setattr(events, "_warned", False)
    monkeypatch.setattr(events.logger, "warning", lambda *a, **k: calls.append("warning"))
    monkeypatch.setattr(events.logger, "debug", lambda *a, **k: calls.append("debug"))
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("METATLAS2_PROGRESS_DIR", str(blocker))
    record("targeted", "p", "setup", DONE)
    record("targeted", "p", "setup", DONE)
    assert calls == ["warning", "debug"]
