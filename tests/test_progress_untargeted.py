"""Progress events recorded by the untargeted pipeline (metatlas2.untargeted.*)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pandas as pd
import pytest

import metatlas2.untargeted.fbmn as fbmn
from metatlas2.untargeted.config import STEP_NAMES
from metatlas2.untargeted.context import RunContext
from metatlas2.untargeted.lims import InMemoryLims
from metatlas2.untargeted.pipeline import run_untargeted_pipeline
from metatlas2.untargeted.status import PolarityTask
from test_untargeted_pipeline import NOW, FakeGnps2, drive  # noqa: F401  (drive is a fixture)
from untargeted_fixtures import PROJECT_JGI, lcmsruns_df, make_config, make_raw_project, simulate_mzmine_outputs


def _events(progress_dir: Path) -> list[dict]:
    files = sorted((progress_dir / "events").glob("*/*/*.json"))
    return [json.loads(p.read_text()) for p in files]


def _keys(events: list[dict]) -> list[tuple]:
    """(step, status, polarity) of each event."""
    return sorted((e["step"], e["status"], e["scope"].get("polarity")) for e in events)


def _task_ctx(tmp_path, row: dict, gnps2=None, **kw) -> RunContext:
    cfg = make_config(tmp_path)
    row = {"Key": 1, "parent_dir": PROJECT_JGI, "output_dir": cfg["paths"]["output_dir"], **row}
    return RunContext(config=cfg, lims=InMemoryLims({"untargeted_tasks": pd.DataFrame([row])}),
                      gnps2=gnps2 or FakeGnps2(), clock=lambda: NOW, **kw)


def test_step_order_includes_eb_status():
    assert STEP_NAMES.index("FBMN_Status") < STEP_NAMES.index("EB_Status") < STEP_NAMES.index("FBMN_Submit")
    assert len(STEP_NAMES) == 8


def test_full_lifecycle_records_each_step(tmp_path, drive, _progress_events_in_tmp):
    progress_dir = _progress_events_in_tmp
    cfg = make_config(tmp_path)
    raw = tmp_path / "raw_data"
    names = make_raw_project(raw, "jgi", PROJECT_JGI)
    lims = InMemoryLims({"lcmsrun_plus": lcmsruns_df(PROJECT_JGI, names, raw, "jgi", NOW - 5 * 3600),
                         "untargeted_tasks": pd.DataFrame(columns=["parent_dir"])})
    fake = FakeGnps2()
    queue = tmp_path / "queue.tsv"
    ctx = RunContext(config=cfg, lims=lims, gnps2=fake, sbatch_queue_file=str(queue), clock=lambda: NOW)

    # Run 1: project discovered (the origin event) and MZmine queued.
    assert run_untargeted_pipeline(ctx)
    run1 = _events(progress_dir)
    assert _keys(run1) == [("discovered", "done", None),
                           ("mzmine", "in-progress", "NEG"), ("mzmine", "in-progress", "POS")]
    assert all(e["workflow"] == "untargeted" and e["unit"] == PROJECT_JGI for e in run1)
    discovered = next(e for e in run1 if e["step"] == "discovered")
    assert discovered["detail"] == "POS: 6 files, NEG: 6 files"

    tasks = [PolarityTask(cfg["paths"]["output_dir"], PROJECT_JGI, p) for p in ("positive", "negative")]
    for i, t in enumerate(tasks):
        t.path("mzmine_job_id").write_text(f"{t.prefix}={100 + i}\n")
        t.path("mzmine_status").write_text(f"RUNNING {100 + i} {NOW:.0f}\nDONE {NOW:.0f}\n")
        simulate_mzmine_outputs(t)
    queue.unlink()

    # Run 2: MZmine done -> FBMN and EB submitted.
    assert run_untargeted_pipeline(ctx)
    run2 = _events(progress_dir)[len(run1):]
    assert _keys(run2) == [("eb", "in-progress", "NEG"), ("eb", "in-progress", "POS"),
                           ("fbmn", "in-progress", "NEG"), ("fbmn", "in-progress", "POS"),
                           ("mzmine", "done", "NEG"), ("mzmine", "done", "POS")]
    mz = next(e for e in run2 if e["step"] == "mzmine" and e["scope"]["polarity"] == "POS")
    assert "MS/MS spectra" in mz["detail"]
    for e in run2:
        if e["step"] in ("fbmn", "eb"):
            assert e["link"].startswith("https://gnps2.org/status?task=")

    # Run 3: nothing changed on GNPS2 -> Step 4 rewrites the same statuses, EB is polled: no events.
    before = len(_events(progress_dir))
    assert run_untargeted_pipeline(ctx)
    assert len(_events(progress_dir)) == before
    assert not any(t.exists("eb_status") for t in tasks)

    # Run 4: GNPS2 finishes -> FBMN done, EB done (marker written), downloads, upload.
    for k in fake.status:
        fake.status[k] = "DONE"
    assert run_untargeted_pipeline(ctx)
    run4 = _events(progress_dir)[before:]
    assert _keys(run4) == [("eb", "done", "NEG"), ("eb", "done", "POS"),
                           ("fbmn", "done", "NEG"), ("fbmn", "done", "POS"),
                           ("gnps2_download", "done", "NEG"), ("gnps2_download", "done", "POS"),
                           ("upload", "done", None)]
    assert all(t.path("eb_status").read_text().startswith("DONE ") for t in tasks)

    # Run 5: everything final -> nothing new.
    before = len(_events(progress_dir))
    assert run_untargeted_pipeline(ctx)
    assert len(_events(progress_dir)) == before


def test_not_relevant_cascades_and_direct_detail_wins(tmp_path, _progress_events_in_tmp):
    ctx = _task_ctx(tmp_path, {"mzmine_pos_status": "04 running", "mzmine_neg_status": "04 running",
                               "fbmn_pos_status": "13 waiting", "fbmn_neg_status": "13 waiting"})
    df = ctx.get_tasks()
    i = df.index[0]
    df.loc[i, "mzmine_neg_status"] = "12 not relevant"
    df.loc[i, "fbmn_neg_status"] = "12 not relevant"
    ctx.note_progress(PROJECT_JGI, "fbmn", "negative", "fewer than 2 MS/MS spectra")
    ctx.write_task_updates(df, [i], ["mzmine_neg_status", "fbmn_neg_status"])

    events = _events(_progress_events_in_tmp)
    assert _keys(events) == [("eb", "na", "NEG"), ("fbmn", "na", "NEG"),
                             ("gnps2_download", "na", "NEG"), ("mzmine", "na", "NEG")]
    assert next(e for e in events if e["step"] == "fbmn")["detail"] == "fewer than 2 MS/MS spectra"
    assert next(e for e in events if e["step"] == "eb")["detail"] == "mzmine is 12 not relevant"

    # Writing the same values again records nothing.
    ctx.write_task_updates(df, [i], ["mzmine_neg_status", "fbmn_neg_status"])
    assert len(_events(_progress_events_in_tmp)) == 4


def test_dry_run_records_nothing(tmp_path, _progress_events_in_tmp):
    ctx = _task_ctx(tmp_path, {}, dry_run=True)
    ctx.progress(PROJECT_JGI, "mzmine", "done", polarity="POS")
    assert _events(_progress_events_in_tmp) == []


# -- Step 5: EB_Status -------------------------------------------------------------------------


class CountingGnps2(FakeGnps2):
    def __init__(self):
        super().__init__()
        self.polled: list[str] = []

    def check_status(self, task_id):
        self.polled.append(task_id)
        return super().check_status(task_id)


def _eb_ctx(tmp_path, status: str | None, task_id: str = "a" * 32, **kw):
    gnps2 = CountingGnps2()
    if status:
        gnps2.status[task_id] = status
    ctx = _task_ctx(tmp_path, {"mzmine_pos_status": "07 complete", "mzmine_neg_status": "12 not relevant",
                               "fbmn_pos_status": "04 running", "fbmn_neg_status": "12 not relevant"},
                    gnps2=gnps2, **kw)
    task = PolarityTask(ctx.output_dir, PROJECT_JGI, "positive")
    task.directory.mkdir()
    task.path("eb_task").write_text(f"{task.prefix}={task_id}\n")
    return ctx, task, gnps2


@pytest.mark.parametrize("gnps2_status, expected", [("DONE", "done"), ("FAILED", "failed")])
def test_eb_status_final_writes_marker_and_event(tmp_path, _progress_events_in_tmp, gnps2_status, expected):
    ctx, task, gnps2 = _eb_ctx(tmp_path, gnps2_status)
    fbmn.update_eb_status(ctx)
    assert fbmn.read_eb_status_marker(task.path("eb_status")) == (gnps2_status, "a" * 32)
    [event] = _events(_progress_events_in_tmp)
    assert (event["step"], event["status"], event["scope"]["polarity"]) == ("eb", expected, "POS")
    assert event["link"] == f"https://gnps2.org/status?task={'a' * 32}"

    # A final status is not polled again.
    fbmn.update_eb_status(ctx)
    assert gnps2.polled == ["a" * 32]
    assert len(_events(_progress_events_in_tmp)) == 1


def test_eb_status_running_writes_nothing(tmp_path, _progress_events_in_tmp):
    ctx, task, gnps2 = _eb_ctx(tmp_path, "RUNNING")
    fbmn.update_eb_status(ctx)
    assert gnps2.polled == ["a" * 32]
    assert not task.exists("eb_status")
    assert _events(_progress_events_in_tmp) == []


def test_eb_status_skips_old_task_files(tmp_path, _progress_events_in_tmp):
    ctx, task, gnps2 = _eb_ctx(tmp_path, "DONE")
    old = time.time() - 31 * 86400
    os.utime(task.path("eb_task"), (old, old))
    fbmn.update_eb_status(ctx)
    assert gnps2.polled == []
    assert not task.exists("eb_status")


def test_eb_status_repolls_when_marker_is_for_another_task(tmp_path, _progress_events_in_tmp):
    ctx, task, gnps2 = _eb_ctx(tmp_path, "DONE", task_id="b" * 32)
    task.path("eb_status").write_text(f"FAILED 1 {'a' * 32}\n")
    fbmn.update_eb_status(ctx)
    assert gnps2.polled == ["b" * 32]
    assert fbmn.read_eb_status_marker(task.path("eb_status")) == ("DONE", "b" * 32)


def test_eb_status_dry_run_writes_nothing(tmp_path, _progress_events_in_tmp):
    ctx, task, _gnps2 = _eb_ctx(tmp_path, "DONE", dry_run=True)
    fbmn.update_eb_status(ctx)
    assert not task.exists("eb_status")
    assert _events(_progress_events_in_tmp) == []


# -- EB submission -----------------------------------------------------------------------------


class RejectingGnps2(FakeGnps2):
    def __init__(self, response):
        super().__init__()
        self.response = response

    def submit(self, params):
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def _submit_eb(tmp_path, gnps2, monkeypatch, local_raw="raw"):
    monkeypatch.setattr(fbmn, "build_eb_file_list", lambda *a: "f1.mzML;f2.mzML")
    ctx = _task_ctx(tmp_path, {}, gnps2=gnps2)
    task = PolarityTask(ctx.output_dir, PROJECT_JGI, "positive")
    task.directory.mkdir()
    fbmn._submit_everything_bagel(ctx, task, local_raw, "raw_data/jgi", "meta.tsv")
    return task


def test_eb_not_submitted_records_failed(tmp_path, monkeypatch, _progress_events_in_tmp):
    _submit_eb(tmp_path, FakeGnps2(), monkeypatch, local_raw=None)
    [event] = _events(_progress_events_in_tmp)
    assert (event["step"], event["status"]) == ("eb", "failed")
    assert event["detail"].startswith("not submitted: Raw data directory not found")


def test_eb_submit_error_records_failed_and_raises(tmp_path, monkeypatch, _progress_events_in_tmp):
    with pytest.raises(RuntimeError):
        _submit_eb(tmp_path, RejectingGnps2(RuntimeError("503")), monkeypatch)
    [event] = _events(_progress_events_in_tmp)
    assert (event["step"], event["status"], event["detail"]) == ("eb", "failed", "submission failed: 503")


def test_eb_without_task_id_records_failed(tmp_path, monkeypatch, _progress_events_in_tmp):
    task = _submit_eb(tmp_path, RejectingGnps2({}), monkeypatch)
    [event] = _events(_progress_events_in_tmp)
    assert (event["step"], event["status"], event["detail"]) == ("eb", "failed", "GNPS2 returned no task ID")
    assert not task.exists("eb_task")


def test_eb_resubmission_clears_old_marker(tmp_path, monkeypatch, _progress_events_in_tmp):
    monkeypatch.setattr(fbmn, "build_eb_file_list", lambda *a: "f1.mzML")
    ctx = _task_ctx(tmp_path, {})
    task = PolarityTask(ctx.output_dir, PROJECT_JGI, "positive")
    task.directory.mkdir()
    task.path("eb_status").write_text("FAILED 1 old\n")
    fbmn._submit_everything_bagel(ctx, task, "raw", "raw_data/jgi", "meta.tsv")
    assert not task.exists("eb_status")
    [event] = _events(_progress_events_in_tmp)
    assert (event["step"], event["status"]) == ("eb", "in-progress")


# -- Step 7: GNPS2 download --------------------------------------------------------------------


class FailingDownloads(FakeGnps2):
    def download(self, url, target):
        return False


def test_download_failure_is_recorded_once(tmp_path, _progress_events_in_tmp):
    ctx = _task_ctx(tmp_path, {"mzmine_pos_status": "07 complete", "mzmine_neg_status": "12 not relevant",
                               "fbmn_pos_status": "07 complete", "fbmn_neg_status": "12 not relevant"},
                    gnps2=FailingDownloads())
    task = PolarityTask(ctx.output_dir, PROJECT_JGI, "positive")
    task.directory.mkdir()
    task.path("fbmn_task").write_text(f"{task.prefix}={'c' * 32}\n")
    fbmn.download_fbmn_results(ctx)
    fbmn.download_fbmn_results(ctx)
    [event] = _events(_progress_events_in_tmp)
    assert (event["step"], event["status"], event["scope"]["polarity"]) == ("gnps2_download", "failed", "POS")
    assert event["detail"] == "could not download the network graphml and library results table"
