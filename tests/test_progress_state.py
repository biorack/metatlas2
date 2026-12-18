"""Tests for metatlas2.progress.state: folding events into per-unit state."""

from __future__ import annotations

import json
import random
from datetime import datetime, timezone
from pathlib import Path

from metatlas2.progress.events import DONE, FAILED, IN_PROGRESS
from metatlas2.progress.state import ProgressState, analysis_key, parse_project_name, run_key

PROJECT = "20261207_JGI_PB_511565_Soil_EXP120A_QE-HF_HILICZ_USHXG02306"
ANALYSES = [
    {"polarity": "NEG", "atlas": "EMA", "category": "REF", "chromatography": "HILICZ"},
    {"polarity": "POS", "atlas": "EMA", "category": "REF", "chromatography": "HILICZ"},
]

_clock = [0]


def ev(workflow: str, unit: str, step: str, status: str, **scope) -> tuple[dict, str]:
    _clock[0] += 1
    ts = f"2026-12-18T10:{_clock[0] // 60:02d}:{_clock[0] % 60:02d}.000000Z"
    event = {"workflow": workflow, "unit": unit, "step": step, "status": status, "ts": ts,
             "user": "alice", "scope": scope, "detail": None, "link": None}
    return event, f"{ts}_{_clock[0]}.json"


def test_parse_project_name() -> None:
    meta = parse_project_name(PROJECT)
    assert meta == {"acquired": "2026-12-07", "owner": "JGI", "pi": "PB", "proposal": "511565",
                    "chromatography": "HILICZ"}
    assert parse_project_name("odd")["owner"] == ""


def test_fold_is_order_independent() -> None:
    evs = [
        ev("untargeted", PROJECT, "discovered", DONE),
        ev("untargeted", PROJECT, "mzmine", IN_PROGRESS, polarity="negative"),
        ev("untargeted", PROJECT, "mzmine", DONE, polarity="NEG"),
        ev("targeted", PROJECT, "setup", DONE, rta=0, tga=0, analyses=ANALYSES),
        ev("targeted", PROJECT, "curation", IN_PROGRESS, rta=0, tga=0, polarity="NEG", atlas="EMA"),
        ev("targeted", PROJECT, "curation", DONE, rta=0, tga=0, polarity="NEG", atlas="EMA"),
        ev("standards", "std_run", "setup", DONE),
    ]
    a, b = ProgressState(), ProgressState()
    for e in evs:
        a.apply(*e)
    shuffled = list(evs)
    random.Random(4).shuffle(shuffled)
    for e in shuffled:
        b.apply(*e)
    a.data.pop("processed"), b.data.pop("processed")
    assert a.data["untargeted"] == b.data["untargeted"]
    assert a.data["targeted_analyses"] == b.data["targeted_analyses"]
    assert a.untargeted(PROJECT)["steps"]["mzmine:NEG"]["status"] == DONE


def test_origin_gates_rows() -> None:
    state = ProgressState()
    state.apply(*ev("untargeted", PROJECT, "mzmine", DONE, polarity="NEG"))
    state.apply(*ev("targeted", PROJECT, "curation", DONE, rta=0, tga=0, polarity="NEG", atlas="EMA"))
    state.apply(*ev("standards", "std_run", "deposit", DONE))
    assert state.untargeted(PROJECT) is None
    assert state.targeted_rows(run_key(PROJECT, 0, 0)) == []
    assert state.standards("std_run") is None
    assert not state.project_has_origin(PROJECT)


def test_each_rta_tga_gets_its_own_rows() -> None:
    state = ProgressState()
    state.apply(*ev("targeted", PROJECT, "setup", DONE, rta=0, tga=0, analyses=ANALYSES))
    state.apply(*ev("targeted", PROJECT, "setup", DONE, rta=0, tga=1, analyses=ANALYSES))
    state.apply(*ev("targeted", PROJECT, "rt_alignment", DONE, rta=0, tga=1))
    state.apply(*ev("targeted", PROJECT, "auto_id", DONE, rta=0, tga=1, polarity="POS", atlas="EMA"))
    rows0 = state.targeted_rows(run_key(PROJECT, 0, 0))
    rows1 = state.targeted_rows(run_key(PROJECT, 0, 1))
    assert [(r.polarity, r.atlas) for r in rows1] == [("NEG", "EMA"), ("POS", "EMA")]
    assert all("rt_alignment" not in r.steps for r in rows0)
    pos1 = next(r for r in rows1 if r.polarity == "POS")
    assert pos1.steps["rt_alignment"]["status"] == DONE and pos1.steps["auto_id"]["status"] == DONE
    assert pos1.chromatography == "HILICZ" and pos1.type == "standard"
    assert state.runs_of_project(PROJECT) == [run_key(PROJECT, 0, 0), run_key(PROJECT, 0, 1)]


def test_touched_tokens() -> None:
    state = ProgressState()
    rkey = run_key(PROJECT, 0, 0)
    assert state.apply(*ev("targeted", PROJECT, "setup", DONE, rta=0, tga=0)) == {("run", rkey), ("project", PROJECT)}
    akey = analysis_key(PROJECT, 0, 0, "NEG", "EMA")
    assert state.apply(*ev("targeted", PROJECT, "summary", DONE, rta=0, tga=0, polarity="NEG", atlas="EMA")) == {
        ("analysis", akey), ("project", PROJECT)}
    assert state.apply(*ev("untargeted", PROJECT, "upload", DONE)) == {("untargeted", PROJECT), ("project", PROJECT)}
    assert state.apply(*ev("standards", "s", "setup", DONE)) == {("standards", "s")}


def test_setup_failure_gives_placeholder_row() -> None:
    state = ProgressState()
    state.apply(*ev("targeted", PROJECT, "setup", FAILED, rta=0, tga=0))
    rows = state.targeted_rows(run_key(PROJECT, 0, 0))
    assert len(rows) == 1 and rows[0].polarity == "" and rows[0].steps["setup"]["status"] == FAILED


def test_custom_flag_and_reclassify() -> None:
    state = ProgressState()
    rkey = run_key(PROJECT, 0, 2)
    state.apply(*ev("targeted", PROJECT, "setup", DONE, rta=0, tga=2, analyses=ANALYSES, custom=True))
    assert {r.type for r in state.targeted_rows(rkey)} == {"custom"}
    # Later analysis events without the flag do not reset it.
    state.apply(*ev("targeted", PROJECT, "curation", DONE, rta=0, tga=2, polarity="NEG", atlas="EMA"))
    assert {r.type for r in state.targeted_rows(rkey)} == {"custom"}
    # One analysis reclassified back to standard.
    state.apply(*ev("targeted", PROJECT, "reclassify", DONE, rta=0, tga=2, polarity="NEG", atlas="EMA",
                    type="standard"))
    types = {r.polarity: r.type for r in state.targeted_rows(rkey)}
    assert types == {"NEG": "standard", "POS": "custom"}
    # A newer run-level reclassify wins over the older analysis-level one.
    state.apply(*ev("targeted", PROJECT, "reclassify", DONE, rta=0, tga=2, type="custom"))
    assert {r.type for r in state.targeted_rows(rkey)} == {"custom"}


def test_standards_meta() -> None:
    state = ProgressState()
    state.apply(*ev("standards", "std", "setup", DONE))
    state.apply(*ev("standards", "std", "annotation", DONE, annotation_run_id=3))
    state.apply(*ev("standards", "std", "annotation", IN_PROGRESS, annotation_run_id=2))
    entry = state.standards("std")
    assert entry["meta"] == {"analyst": "alice", "annotation_run_id": 3}


def test_event_files_processing_and_persistence(tmp_path: Path) -> None:
    events_dir = tmp_path / "events"
    for month, name in (("2026/09", "a.json"), ("2026/12", "b.json"), ("2026/12", "c.json")):
        (events_dir / month).mkdir(parents=True, exist_ok=True)
        (events_dir / month / name).write_text("{}")
    (events_dir / "2026/12/.tmp.json").write_text("{}")
    state = ProgressState()
    assert [p.name for _, p in state.new_event_files(events_dir)] == ["a.json", "b.json", "c.json"]
    state.mark_processed("2026/09", ["a.json"])
    state.mark_processed("2026/12", ["b.json"])
    assert [p.name for _, p in state.new_event_files(events_dir)] == ["c.json"]
    state.close_old_months(events_dir, now=datetime(2026, 12, 18, tzinfo=timezone.utc))
    assert state.data["complete_months"] == ["2026/09"] and "2026/09" not in state.data["processed"]
    path = tmp_path / "state.json"
    state.save(path)
    again = ProgressState.load(path)
    assert again.data == json.loads(path.read_text())
    assert [p.name for _, p in again.new_event_files(events_dir)] == ["c.json"]
