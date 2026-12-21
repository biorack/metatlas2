"""Progress events recorded by the standards-annotation workflow (metatlas2.standards_annotation.*)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from metatlas2.standards_annotation import standards_annotation_db as db
from metatlas2.standards_annotation import standards_annotation_gui as gui
from metatlas2.standards_annotation import standards_annotation_rt_align as align
from metatlas2.standards_annotation import standards_annotation_summary as summary
from metatlas2.standards_annotation.deposit_ref_standards_atlas_and_msms_refs import run_atlas_and_msms_deposit
from metatlas2.standards_annotation.run_standards_annotation import run_standards_annotation
from metatlas2.standards_annotation.standards_annotation_rt_align import run_reverse_rt_align
from test_standards_annotation_review import (  # noqa: F401  (fixtures)
    deposit_project,
    isolated_data_dir,
    mock_standards_drive_upload,
    project,
)

CONFIG = {"project": {"standards_run_name": "run", "owner": "jgi"}}
DRIVE_URL = "https://drive.google.com/drive/folders/review"


def _events(progress_dir: Path, step: str | None = None) -> list[dict]:
    files = sorted((progress_dir / "events").glob("*/*/*.json"))
    events = [json.loads(p.read_text()) for p in files]
    return [e for e in events if step is None or e["step"] == step]


# -- setup -----------------------------------------------------------------------------------


def _setup(tmp_path, monkeypatch, extraction, csv_text: str = "compound_name\nA\n") -> Path:
    root = tmp_path / "new-project"
    config_file = tmp_path / "config.yaml"
    config_file.write_text("project: {}\n")
    input_file = tmp_path / "standards.csv"
    input_file.write_text(csv_text)
    config = {"project": {**CONFIG["project"], "standards_input_file": str(input_file)}}
    monkeypatch.setattr("metatlas2.shared_tools.load_tools.load_standards_config", lambda _: config)
    monkeypatch.setattr(db, "get_project_output_root", lambda _: root)
    monkeypatch.setattr(db, "get_project_db_path", lambda _: str(root / "run.duckdb"))
    monkeypatch.setattr(db, "get_raw_data_root", lambda _: str(tmp_path))
    monkeypatch.setattr(db, "create_project_db", lambda path: None)
    monkeypatch.setattr("metatlas2.standards_annotation.standards_annotation_tools.run_standards_extraction",
                        extraction)
    monkeypatch.setattr("metatlas2.shared_tools.notebook_generator.generate_standards_annotation_notebook",
                        lambda **_: str(root / "notebook.ipynb"))
    return config_file


def _data(ms1_rows: int, failures=()) -> SimpleNamespace:
    return SimpleNamespace(
        expanded_table=pd.DataFrame({"compound_name": ["A", "A", "B"], "file_path": ["f1", "f2", "f1"]}),
        ms1_df=pd.DataFrame({"x": range(ms1_rows)}),
        extraction_failures=list(failures),
    )


def test_setup_done_lists_failed_extraction_groups(tmp_path, monkeypatch, _progress_events_in_tmp):
    data = _data(3, ["NEG HILIC: extraction failed (RuntimeError: boom)"])
    run_standards_annotation(str(_setup(tmp_path, monkeypatch, lambda *a, **k: data)))
    events = _events(_progress_events_in_tmp)
    assert [(e["step"], e["status"]) for e in events] == [("setup", "in-progress"), ("setup", "done")]
    assert events[-1]["workflow"] == "standards" and events[-1]["unit"] == "run"
    assert events[-1]["detail"] == "2 compounds, 2 files; NEG HILIC: extraction failed (RuntimeError: boom)"


def test_setup_records_the_input_project_names(tmp_path, monkeypatch, _progress_events_in_tmp):
    csv_text = "compound_name,project_name\nA,P1\nB, P1 \nC,P2\nD,\n"
    run_standards_annotation(str(_setup(tmp_path, monkeypatch, lambda *a, **k: _data(1), csv_text)))
    assert {e["scope"].get("project") for e in _events(_progress_events_in_tmp)} == {"P1, P2"}


def test_setup_without_project_name_column_records_no_project(tmp_path, monkeypatch, _progress_events_in_tmp):
    run_standards_annotation(str(_setup(tmp_path, monkeypatch, lambda *a, **k: _data(1))))
    assert all("project" not in e["scope"] for e in _events(_progress_events_in_tmp))


def test_setup_without_extracted_data_is_failed(tmp_path, monkeypatch, _progress_events_in_tmp):
    run_standards_annotation(str(_setup(tmp_path, monkeypatch, lambda *a, **k: _data(0))))
    assert _events(_progress_events_in_tmp)[-1]["status"] == "failed"


def test_setup_exception_is_failed_and_raised(tmp_path, monkeypatch, _progress_events_in_tmp):
    def extraction(*_a, **_k):
        raise RuntimeError("raw data missing")

    with pytest.raises(RuntimeError):
        run_standards_annotation(str(_setup(tmp_path, monkeypatch, extraction)))
    last = _events(_progress_events_in_tmp)[-1]
    assert (last["step"], last["status"], last["detail"]) == ("setup", "failed", "RuntimeError: raw data missing")


def test_setup_of_existing_run_records_nothing(tmp_path, monkeypatch, _progress_events_in_tmp):
    config_file = _setup(tmp_path, monkeypatch, lambda *a, **k: _data(1))
    (tmp_path / "new-project").mkdir()
    with pytest.raises(FileExistsError):
        run_standards_annotation(str(config_file))
    assert _events(_progress_events_in_tmp) == []


# -- annotation (GUI and summary) ----------------------------------------------------------------


class _StopGui(Exception):
    pass


def _open_gui(project_db, monkeypatch, annotation_run_id=None):
    """Run the GUI factory only up to loading peaks (after the progress event)."""
    def stop(*_a, **_k):
        raise _StopGui

    monkeypatch.setattr(gui.sadb, "load_peaks", stop)
    data = SimpleNamespace(project_db_path=project_db, ms1_df=pd.DataFrame(), ms2_df=pd.DataFrame(),
                           tic_by_file={}, expanded_table=pd.DataFrame(), config=CONFIG)
    with pytest.raises(_StopGui):
        gui.build_standards_annotation_gui(data, {**CONFIG, "gui": {}}, port=0,
                                           annotation_run_id=annotation_run_id)


def _summarize(project_db, tmp_path, monkeypatch, **kw):
    monkeypatch.setattr(db, "get_project_output_root", lambda _: tmp_path)
    monkeypatch.setattr(summary, "make_standards_annotation_figures", lambda **_: None)
    monkeypatch.setattr(summary, "display", lambda *_: None)
    summary.run_standards_annotation_summary(SimpleNamespace(config=CONFIG, project_db_path=project_db), **kw)


def test_gui_draft_records_annotation_in_progress(project, monkeypatch, _progress_events_in_tmp):
    _open_gui(project, monkeypatch)
    [event] = _events(_progress_events_in_tmp)
    assert (event["step"], event["status"], event["unit"]) == ("annotation", "in-progress", "run")
    assert event["scope"]["annotation_run_id"] == 1


def test_gui_read_only_run_records_nothing(project, tmp_path, monkeypatch, _progress_events_in_tmp):
    _summarize(project, tmp_path, monkeypatch, upload_to_gdrive=False)
    before = len(_events(_progress_events_in_tmp))
    _open_gui(project, monkeypatch, annotation_run_id=1)
    assert len(_events(_progress_events_in_tmp)) == before


def test_summary_freeze_records_annotation_done_with_link(project, tmp_path, monkeypatch, _progress_events_in_tmp):
    _summarize(project, tmp_path, monkeypatch)
    [event] = _events(_progress_events_in_tmp, "annotation")
    assert (event["status"], event["link"]) == ("done", DRIVE_URL)
    assert event["detail"] == "annotation run 1 frozen: 1 compounds"
    assert event["scope"]["annotation_run_id"] == 1


def test_summary_validation_error_records_nothing(project, tmp_path, monkeypatch, _progress_events_in_tmp):
    _summarize(project, tmp_path, monkeypatch, upload_to_gdrive=False)
    with pytest.raises(ValueError, match="No draft annotation run"):
        _summarize(project, tmp_path, monkeypatch)
    assert len(_events(_progress_events_in_tmp, "annotation")) == 1


def test_summary_upload_failure_still_records_done(project, tmp_path, monkeypatch, mock_standards_drive_upload,
                                                   _progress_events_in_tmp):
    mock_standards_drive_upload.side_effect = RuntimeError("no rclone remote")
    with pytest.raises(RuntimeError):
        _summarize(project, tmp_path, monkeypatch)
    [event] = _events(_progress_events_in_tmp, "annotation")
    assert (event["status"], event["link"]) == ("done", None)
    assert event["detail"].endswith("; Google Drive upload failed")


# -- RT alignment ------------------------------------------------------------------------------


@pytest.mark.parametrize("skip", [False, True])
def test_rt_alignment_records_alignment_run(project, tmp_path, monkeypatch, _progress_events_in_tmp, skip):
    alignment = tmp_path / "outputs" / "annotation_run_1" / "rt_alignment_4"
    monkeypatch.setattr("metatlas2.shared_tools.load_tools.load_standards_config", lambda _: CONFIG)
    monkeypatch.setattr(db, "get_project_output_root", lambda _: tmp_path)
    monkeypatch.setattr(db, "get_project_db_path", lambda _: project)
    monkeypatch.setattr(align, "run_reverse_rt_alignment", Mock(return_value=(4, alignment)))
    monkeypatch.setattr(align, "display", Mock())
    run_reverse_rt_align("config.yaml", 1, skip_rt_alignment=skip)
    events = _events(_progress_events_in_tmp, "rt_alignment")
    assert [e["status"] for e in events] == ["in-progress", "done"]
    assert events[-1]["scope"] == {"annotation_run_id": 1, "alignment_run_id": 4}
    assert events[-1]["link"] == DRIVE_URL
    assert ("skipped" in events[-1]["detail"]) is skip


def test_rt_alignment_error_is_failed(project, tmp_path, monkeypatch, _progress_events_in_tmp):
    monkeypatch.setattr("metatlas2.shared_tools.load_tools.load_standards_config", lambda _: CONFIG)
    monkeypatch.setattr(db, "get_project_output_root", lambda _: tmp_path)
    monkeypatch.setattr(db, "get_project_db_path", lambda _: project)
    monkeypatch.setattr(align, "run_reverse_rt_alignment", Mock(side_effect=ValueError("run 1 is a draft")))
    with pytest.raises(ValueError):
        run_reverse_rt_align("config.yaml", 1)
    assert _events(_progress_events_in_tmp, "rt_alignment")[-1]["status"] == "failed"


# -- deposit preview and deposit --------------------------------------------------------------------


def test_deposit_preview_then_deposit(deposit_project, _progress_events_in_tmp):
    run_atlas_and_msms_deposit("config", 1, 1, dry_run=True)
    preview = _events(_progress_events_in_tmp, "deposit_preview")
    assert [e["status"] for e in preview] == ["in-progress", "done"]
    assert preview[-1]["scope"] == {"annotation_run_id": 1, "alignment_run_id": 1, "deposit_id": 1}
    assert preview[-1]["detail"] == "deposit 1 previewed"

    run_atlas_and_msms_deposit("config", 1, 1, dry_run=False)
    deposit = _events(_progress_events_in_tmp, "deposit")
    assert [e["status"] for e in deposit] == ["in-progress", "done"]
    assert deposit[-1]["detail"] == "deposit 1 deposited (compounds: done, atlas: done, msms: done)"


def test_deposit_detail_shows_skipped_stage(deposit_project, _progress_events_in_tmp):
    run_atlas_and_msms_deposit("config", 1, 1, dry_run=True)
    run_atlas_and_msms_deposit("config", 1, 1, dry_run=False, skip_msms_refs_deposit=True)
    last = _events(_progress_events_in_tmp, "deposit")[-1]
    assert last["status"] == "done"  # a skipped stage is finished (sa_deposits.status = deposited)
    assert last["detail"] == "deposit 1 deposited (compounds: done, atlas: done, msms: skipped)"


def test_deposit_argument_errors(deposit_project, _progress_events_in_tmp):
    before = _events(_progress_events_in_tmp)
    with pytest.raises(ValueError, match="ANNOTATION_RUN_ID and ALIGNMENT_RUN_ID"):
        run_atlas_and_msms_deposit("config", 1, None)
    assert _events(_progress_events_in_tmp) == before  # nothing to attach the event to
    with pytest.raises(ValueError, match="DRY_RUN = True first"):
        run_atlas_and_msms_deposit("config", 1, 1, dry_run=False)
    assert _events(_progress_events_in_tmp, "deposit")[-1]["status"] == "failed"
