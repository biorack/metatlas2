"""Progress events recorded by the targeted workflow (metatlas2.targeted.workflows / run_targeted_analysis)."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

import metatlas2.shared_tools.gdrive_upload as gdu
import metatlas2.shared_tools.load_tools as ldt
import metatlas2.targeted.run_targeted_analysis as rta
import metatlas2.targeted.workflows as wfs
from metatlas2.shared_tools.workflow_objects import Project

PROJECT = "20261207_JGI_PB_511565_Soil_EXP120A_QE-HF_HILICZ_USHXG02306"

CONFIG_YAML = textwrap.dedent("""\
    GENERAL:
      owner: jgi
      {custom}
    RT_ALIGNMENT:
      HILICZ:
        ATLAS:
          uid: qc-uid
          polarity: POS
        PARAMS: {{}}
    TARGETED_ANALYSES:
      HILICZ:
        NEG:
          REF:
            EMA:
              ATLAS:
                uid: neg-uid
              PARAMS: {{}}
        POS:
          REF:
            EMA:
              ATLAS:
                uid: pos-uid
              PARAMS: {{}}
""")


def _config(custom: str = ""):
    return ldt.load_metatlas2_config_from_string(CONFIG_YAML.format(custom=custom))


def _events(progress_dir: Path) -> list[dict]:
    files = sorted((progress_dir / "events").glob("*/*/*.json"))
    return [json.loads(p.read_text()) for p in files]


def _steps(progress_dir: Path) -> list[tuple[str, str]]:
    return [(e["step"], e["status"]) for e in _events(progress_dir)]


# ---------------------------------------------------------------------------
# custom_analysis: config key and CLI flag
# ---------------------------------------------------------------------------
def test_custom_analysis_config_key() -> None:
    assert _config().custom_analysis is False
    assert _config("custom_analysis: true").custom_analysis is True
    assert _config("custom_analysis: false").custom_analysis is False
    with pytest.raises(ValueError, match="custom_analysis"):
        _config("custom_analysis: maybe")


@pytest.mark.parametrize("flag", ["--custom_analysis", "--custom-analysis"])
def test_custom_analysis_cli_flag(monkeypatch: pytest.MonkeyPatch, flag: str) -> None:
    monkeypatch.setattr(sys, "argv", ["prog", "run", "--config", "c.yaml", "--project", PROJECT, flag])
    assert rta.parse_args().custom_analysis is True
    monkeypatch.setattr(sys, "argv", ["prog", "run", "--config", "c.yaml", "--project", PROJECT])
    assert rta.parse_args().custom_analysis is False


def test_slurm_script_passes_custom_flag(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "argv", ["prog", "submit", "--config", "c.yaml", "--project", PROJECT,
                                      "--custom_analysis", "--image", "latest"])
    args = rta.parse_args()
    out = rta.generate_slurm_script(args, {"project_directory": str(tmp_path),
                                           "log_path": str(tmp_path / "run.log")})
    assert "--custom_analysis" in Path(out).read_text()


@pytest.mark.parametrize("pythonpath, expected", [
    (None, "/app"),
    ("/app", "/app"),
    ("/global/cfs/cdirs/metatlas/tools/metatlas2:/app", "/global/cfs/cdirs/metatlas/tools/metatlas2:/app"),
    ("/repo:/app $(id)", "/app"),  # not a plain path list
])
def test_slurm_script_keeps_dev_pythonpath(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                           pythonpath: str | None, expected: str) -> None:
    """`metatlas2.sh --dev submit` sets PYTHONPATH=<repo>:/app; the batch job must use it too."""
    if pythonpath is None:
        monkeypatch.delenv("PYTHONPATH", raising=False)
    else:
        monkeypatch.setenv("PYTHONPATH", pythonpath)
    monkeypatch.setattr(sys, "argv", ["prog", "submit", "--config", "c.yaml", "--project", PROJECT,
                                      "--image", "latest"])
    out = rta.generate_slurm_script(rta.parse_args(), {"project_directory": str(tmp_path),
                                                       "log_path": str(tmp_path / "run.log")})
    script = Path(out).read_text()
    assert f"--env=PYTHONPATH={expected} \\" in script
    # sbatch starts in the submit directory; it must not shadow the image's code.
    assert "--env=PYTHONSAFEPATH=1 \\" in script


def test_config_error_records_failed_setup(monkeypatch: pytest.MonkeyPatch, _progress_events_in_tmp: Path,
                                           tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "argv", ["prog", "run", "--config", str(tmp_path / "missing.yaml"), "--project",
                                      PROJECT, "--analysis-num", "3", "--custom_analysis"])
    with pytest.raises(FileNotFoundError):
        rta.main()
    [event] = _events(_progress_events_in_tmp)
    assert (event["step"], event["status"], event["unit"]) == ("setup", "failed", PROJECT)
    assert event["scope"] == {"rta": 0, "tga": 3, "custom": True}
    assert event["detail"].startswith("FileNotFoundError")


# ---------------------------------------------------------------------------
# workflow stages
# ---------------------------------------------------------------------------
def test_project_setup_records_analyses_and_custom(monkeypatch: pytest.MonkeyPatch,
                                                   _progress_events_in_tmp: Path) -> None:
    stored = _config("custom_analysis: true")

    def fake_setup(self, **kwargs):
        self.config = stored

    monkeypatch.setattr(Project, "setup", fake_setup)
    wfs.run_project_setup(PROJECT, _config(), paths={}, rt_alignment_number=0, analysis_number=1)
    start, done = _events(_progress_events_in_tmp)
    assert (start["status"], start["scope"]) == ("in-progress", {"rta": 0, "tga": 1, "custom": False})
    assert done["status"] == "done" and done["scope"]["custom"] is True  # stored snapshot was custom
    assert done["scope"]["analyses"] == [
        {"polarity": "NEG", "atlas": "EMA", "category": "REF", "chromatography": "HILIC"},
        {"polarity": "POS", "atlas": "EMA", "category": "REF", "chromatography": "HILIC"},
    ]


def test_project_setup_failure(monkeypatch: pytest.MonkeyPatch, _progress_events_in_tmp: Path) -> None:
    def boom(self, **kwargs):
        raise ValueError("Project name does not match")

    monkeypatch.setattr(Project, "setup", boom)
    with pytest.raises(ValueError):
        wfs.run_project_setup(PROJECT, _config(), paths={}, rt_alignment_number=0, analysis_number=0)
    assert _steps(_progress_events_in_tmp) == [("setup", "in-progress"), ("setup", "failed")]


@pytest.mark.parametrize("outcome, status, detail", [
    ("aligned", "done", None),
    ("reused", "done", "reused the existing RTA0 alignment"),
    ("skipped", "na", "skipped (--skip-rt-align): reference atlases used without alignment"),
])
def test_rt_alignment_outcomes(monkeypatch: pytest.MonkeyPatch, _progress_events_in_tmp: Path,
                               outcome: str, status: str, detail: str | None) -> None:
    monkeypatch.setattr(wfs, "_run_rt_alignment", lambda *a, **k: outcome)
    wfs.run_rt_alignment(PROJECT, 0, 0)
    last = _events(_progress_events_in_tmp)[-1]
    assert (last["step"], last["status"], last["detail"]) == ("rt_alignment", status, detail)
    assert last["scope"] == {"rta": 0, "tga": 0}


RUN_PARAMS = {"project_name": PROJECT, "rt_alignment_number": 0, "analysis_number": 2, "chromatography": "HILIC",
              "polarity": "NEG", "atlas_category": "REF", "atlas_name": "EMA", "input_atlas_uid": "x"}


@pytest.mark.parametrize("errors, status", [({}, "done"), ({"adenine ([M+H]+)": "locked"}, "failed")])
def test_curation_gui(monkeypatch: pytest.MonkeyPatch, _progress_events_in_tmp: Path, errors: dict,
                      status: str) -> None:
    monkeypatch.setattr(wfs, "_run_analysis_gui", lambda *a, **k: errors)
    assert wfs.run_analysis_gui(RUN_PARAMS) == errors
    start, end = _events(_progress_events_in_tmp)
    assert (start["step"], start["status"], end["status"]) == ("curation", "in-progress", status)
    assert end["scope"] == {"rta": 0, "tga": 2, "polarity": "NEG", "atlas": "EMA", "category": "REF",
                            "chromatography": "HILIC"}


def _summary_obj(upload: bool | None) -> SimpleNamespace:
    params = {} if upload is None else {"upload_to_gdrive": upload}
    return SimpleNamespace(paths={"project_directory": "/tmp/x"}, rt_alignment_number=0, analysis_number=2,
                           override_parameters={}, ta=SimpleNamespace(params=params))


def test_summary_and_upload(monkeypatch: pytest.MonkeyPatch, _progress_events_in_tmp: Path) -> None:
    monkeypatch.setattr(wfs, "_run_analysis_summary", lambda **k: _summary_obj(True))
    monkeypatch.setattr(wfs.ldt, "change_ownership_to_metatlas_group", lambda **k: None)
    monkeypatch.setattr(gdu, "copy_outputs_to_google_drive", lambda *a, **k: gdu.DriveUploadResult(
        "done", "uploaded", url="https://drive/folder", release_note="Analysis: EMA\nLink: https://drive/folder"))
    wfs.run_analysis_summary(RUN_PARAMS)
    events = _events(_progress_events_in_tmp)
    assert [(e["step"], e["status"]) for e in events] == [
        ("summary", "in-progress"), ("summary", "done"), ("upload", "in-progress"), ("upload", "done")]
    assert events[-1]["link"] == "https://drive/folder" and events[-1]["detail"].startswith("Analysis: EMA")


def test_upload_off_and_failed(monkeypatch: pytest.MonkeyPatch, _progress_events_in_tmp: Path) -> None:
    monkeypatch.setattr(wfs.ldt, "change_ownership_to_metatlas_group", lambda **k: None)
    monkeypatch.setattr(wfs, "_run_analysis_summary", lambda **k: _summary_obj(None))
    wfs.run_analysis_summary(RUN_PARAMS)
    assert _steps(_progress_events_in_tmp)[-1] == ("upload", "na")

    monkeypatch.setattr(wfs, "_run_analysis_summary", lambda **k: _summary_obj(True))
    monkeypatch.setattr(gdu, "copy_outputs_to_google_drive",
                        lambda *a, **k: gdu.DriveUploadResult("failed", "No access to Google Drive remote"))
    wfs.run_analysis_summary(RUN_PARAMS)
    last = _events(_progress_events_in_tmp)[-1]
    assert (last["step"], last["status"], last["detail"]) == ("upload", "failed", "No access to Google Drive remote")


def test_summary_failure_skips_upload(monkeypatch: pytest.MonkeyPatch, _progress_events_in_tmp: Path) -> None:
    def boom(**kwargs):
        raise RuntimeError("Analysis summary aborted: 2 compound(s) could not be saved")

    monkeypatch.setattr(wfs, "_run_analysis_summary", boom)
    with pytest.raises(RuntimeError):
        wfs.run_analysis_summary(RUN_PARAMS)
    assert _steps(_progress_events_in_tmp) == [("summary", "in-progress"), ("summary", "failed")]
