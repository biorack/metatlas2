"""Tests for metatlas2.untargeted.project_setup (Step 1)."""

from __future__ import annotations

import time

import pandas as pd
import pytest

from metatlas2.untargeted.context import RunContext
from metatlas2.untargeted.lims import InMemoryLims
from metatlas2.untargeted.project_setup import (
    build_metadata_df,
    find_raw_data_directory,
    metadata_file_filter,
    raw_data_subdir_for_project,
    scan_project_mzmls,
    update_new_untargeted_tasks,
)
from metatlas2.untargeted.status import PolarityTask
from untargeted_fixtures import (
    PLACEHOLDER,
    PROJECT_EB,
    PROJECT_JGI,
    lcmsruns_df,
    make_config,
    make_raw_project,
    mzml_name,
    set_mtimes,
)

NOW = 2_000_000_000.0
OLD = NOW - 5 * 3600


def _ctx(tmp_path, lcms: pd.DataFrame, tasks: pd.DataFrame | None = None, source: str = "lims",
         **kw) -> RunContext:
    """Context whose Step 1 reads *source* ("lims": the lcmsrun_plus rows given; "disk": raw_data)."""
    cfg = make_config(tmp_path, project_selection={"discovery_source": source})
    lims = InMemoryLims({"lcmsrun_plus": lcms,
                         "untargeted_tasks": tasks if tasks is not None else pd.DataFrame(columns=["parent_dir"])})
    return RunContext(config=cfg, lims=lims, clock=lambda: NOW, **kw)


def test_raw_data_subdir_for_project():
    assert raw_data_subdir_for_project(PROJECT_JGI) == "jgi"
    assert raw_data_subdir_for_project(PROJECT_EB) == "egsb"
    assert raw_data_subdir_for_project("single") == "jgi"


def test_find_raw_data_directory_fallback(tmp_path):
    (tmp_path / "bpb" / PROJECT_JGI).mkdir(parents=True)
    assert find_raw_data_directory(PROJECT_JGI, str(tmp_path), None, ["egsb", "bpb"]).endswith(f"bpb/{PROJECT_JGI}")
    assert find_raw_data_directory(PROJECT_JGI, str(tmp_path), "jgi") is None
    assert find_raw_data_directory("nope", str(tmp_path), None, ["bpb"]) is None


def test_metadata_file_filter_excludes_qc_injbl_istd_blank():
    names = [mzml_name(PROJECT_JGI, "POS", g, i) for i, g in enumerate(
        ["ExCtrl", "Sample", "QC", "InjBl", "ISTD", "Blank"], start=1)]
    names.append(mzml_name(PROJECT_JGI, "NEG", "Sample", 9))
    df = pd.DataFrame({"basename": names})
    kept = metadata_file_filter(df, "POS")
    assert [n.split("_")[12] for n in kept] == ["ExCtrl", "Sample"]
    kept_blank = metadata_file_filter(df, "POS", skip_blank_filter=True)
    assert "Blank" in [n.split("_")[12] for n in kept_blank]


def test_build_metadata_df_quirky_columns():
    names = [mzml_name(PROJECT_JGI, "POS", g, i) for i, g in enumerate(["ExCtrl", "Sample", "QC"], start=1)]
    names.append(mzml_name(PROJECT_JGI, "NEG", "Sample", 9))
    df = pd.DataFrame({"basename": names, "sample_group": ["ExCtrl", "Sample", "QC", "Sample"]})
    meta = build_metadata_df(df, "positive", ["ExCtrl"])
    assert list(meta.columns) == ["filename", "ATTRIBUTE_sampletype", "CONTROL"]
    assert len(meta) == 3  # QC included in metadata (legacy), NEG file excluded
    assert set(meta["CONTROL"]) == {"exctrl"}


def test_step1_creates_inputs_and_inserts_lims_row(tmp_path):
    ctx = _ctx(tmp_path, pd.DataFrame())
    raw = tmp_path / "raw_data"
    names = make_raw_project(raw, "jgi", PROJECT_JGI)
    ctx.lims.tables["lcmsrun_plus"] = lcmsruns_df(PROJECT_JGI, names, raw, "jgi", OLD)
    inserted = update_new_untargeted_tasks(ctx)
    assert list(inserted["parent_dir"]) == [PROJECT_JGI]
    row = ctx.lims.get_table("untargeted_tasks").iloc[0]
    assert row["mzmine_pos_status"] == "01 initiation" and row["fbmn_pos_status"] == "13 waiting"
    assert row["num_pos_files"] == 6  # 2 ExCtrl + 1 TxCtrl + 3 Sample
    assert row["mzmine_parameter_sheet"].endswith("/mzmine-3.7.2-batchparams.xml")  # EXP120B
    assert row["mzmine_parameter_row"] == 2

    task = PolarityTask(ctx.output_dir, PROJECT_JGI, "positive")
    xml = task.path("batch_params").read_text()
    assert PLACEHOLDER not in xml and f"{task.directory / task.prefix}_peak-height.csv" in xml
    filelist = task.path("filelist").read_text().split()
    assert len(filelist) == 6 and all(f.startswith(str(raw / "jgi" / PROJECT_JGI)) for f in filelist)
    meta = pd.read_csv(task.path("metadata"), sep="\t")
    assert len(meta) == 9  # every POS file, including QC/InjBl/ISTD
    sbatch = task.path("mzmine_sbatch").read_text()
    assert "#SBATCH -t 3:00:00" in sbatch and "#SBATCH -A m2650" in sbatch
    assert f"-batch {task.path('batch_params')} -input {task.path('filelist')}" in sbatch
    assert str(task.path("mzmine_status")) in sbatch
    assert task.path("mzmine_runner").read_text() == f"sbatch {task.path('mzmine_sbatch')}"


@pytest.mark.parametrize("case", ["too_new", "no_ms2", "opt_out", "opt_out_transfer_name", "already_tracked"])
def test_step1_skips_ineligible_projects(tmp_path, case):
    ctx = _ctx(tmp_path, pd.DataFrame())
    raw = tmp_path / "raw_data"
    names = make_raw_project(raw, "jgi", PROJECT_JGI)
    epoch = OLD
    if case == "too_new":
        epoch = NOW - 600
    if case == "no_ms2":
        names = [n.replace("_MS2_", "_MS1_") for n in names]
    if case == "opt_out":
        (raw / "jgi" / PROJECT_JGI / "nountargeted.txt").write_text("")
    if case == "opt_out_transfer_name":  # the name the raw-data transfer actually copies
        (raw / "jgi" / PROJECT_JGI / "NO_UNTARGETED.TXT").write_text("")
    if case == "already_tracked":
        ctx.lims.tables["untargeted_tasks"] = pd.DataFrame({"parent_dir": [PROJECT_JGI]})
    ctx.lims.tables["lcmsrun_plus"] = lcmsruns_df(PROJECT_JGI, names, raw, "jgi", epoch)
    assert update_new_untargeted_tasks(ctx) is None
    assert not list((tmp_path / "untargeted_tasks").iterdir())


def test_step1_single_polarity_and_iqx_template(tmp_path):
    ctx = _ctx(tmp_path, pd.DataFrame())
    raw = tmp_path / "raw_data"
    names = make_raw_project(raw, "egsb", PROJECT_EB, polarities=("NEG",))
    ctx.lims.tables["lcmsrun_plus"] = lcmsruns_df(PROJECT_EB, names, raw, "egsb", OLD)
    update_new_untargeted_tasks(ctx)
    row = ctx.lims.get_table("untargeted_tasks").iloc[0]
    assert row["mzmine_pos_status"] == "12 not relevant" and row["num_pos_files"] == 0
    assert row["mzmine_neg_status"] == "01 initiation"
    assert "IQX-" in row["mzmine_parameter_sheet"] and row["mzmine_parameter_row"] == 5
    assert not PolarityTask(ctx.output_dir, PROJECT_EB, "positive").directory.exists()


def test_step1_dry_run_writes_nothing(tmp_path):
    ctx = _ctx(tmp_path, pd.DataFrame(), dry_run=True)
    ctx.lims.dry_run = True
    raw = tmp_path / "raw_data"
    names = make_raw_project(raw, "jgi", PROJECT_JGI)
    ctx.lims.tables["lcmsrun_plus"] = lcmsruns_df(PROJECT_JGI, names, raw, "jgi", OLD)
    inserted = update_new_untargeted_tasks(ctx)
    assert len(inserted) == 1
    assert not list((tmp_path / "untargeted_tasks").iterdir())
    assert ctx.lims.get_table("untargeted_tasks").empty


def test_step1_existing_directory_is_not_overwritten(tmp_path):
    ctx = _ctx(tmp_path, pd.DataFrame())
    raw = tmp_path / "raw_data"
    names = make_raw_project(raw, "jgi", PROJECT_JGI)
    ctx.lims.tables["lcmsrun_plus"] = lcmsruns_df(PROJECT_JGI, names, raw, "jgi", OLD)
    PolarityTask(ctx.output_dir, PROJECT_JGI, "positive").directory.mkdir()
    update_new_untargeted_tasks(ctx)
    row = ctx.lims.get_table("untargeted_tasks").iloc[0]
    assert row["mzmine_pos_status"] == "09 error"  # legacy behaviour
    assert row["mzmine_neg_status"] == "01 initiation"


def test_clock_default_is_wall_time(tmp_path):
    ctx = RunContext(config=make_config(tmp_path), lims=InMemoryLims())
    assert abs(ctx.clock() - time.time()) < 5


# ---------------------------------------------------------------------------
# Disk discovery (PROJECT_SELECTION.discovery_source: disk, the default)
# ---------------------------------------------------------------------------


def _disk_project(raw, subdir, project, epoch=OLD, convert=True, **kw):
    """mzML files (mtime *epoch*) plus, if *convert*, a converted .raw/.h5 pair per mzML."""
    names = make_raw_project(raw, subdir, project, **kw)
    pdir = raw / subdir / project
    if convert:
        for n in names:
            stem = n[: -len(".mzML")]
            (pdir / f"{stem}.raw").write_text("")
            (pdir / f"{stem}.h5").write_text("")
    set_mtimes(pdir, epoch)
    return names


def test_scan_project_mzmls_matches_lcmsrun_plus_columns(tmp_path):
    raw = tmp_path / "raw_data"
    names = _disk_project(raw, "jgi", PROJECT_JGI)
    _disk_project(raw, "egsb", PROJECT_EB, polarities=("NEG",))
    (raw / "jgi" / PROJECT_JGI / "notes.txt").write_text("")
    (raw / "jgi" / PROJECT_JGI / "Other").mkdir()
    (raw / "jgi" / PROJECT_JGI / "Other" / "deeper.mzML").write_text("")  # only two levels are scanned
    (raw / "jgi" / "stray.mzML").write_text("")  # a file directly in the subdir is not a project
    df, not_ready = scan_project_mzmls(str(raw), converted_subdirs=["jgi", "egsb"])
    assert not_ready == {}
    assert list(df.columns) == ["mzml_file", "parent_dir", "timeepoch", "polarity", "sample_group"]
    jgi = df[df["parent_dir"] == PROJECT_JGI].set_index("mzml_file")
    expected = lcmsruns_df(PROJECT_JGI, names, raw, "jgi", OLD).set_index("mzml_file")
    assert sorted(jgi.index) == sorted(expected.index)
    for col in ("parent_dir", "timeepoch", "polarity", "sample_group"):
        assert jgi[col].to_dict() == expected.loc[jgi.index, col].to_dict()
    assert set(df.loc[df["parent_dir"] == PROJECT_EB, "polarity"]) == {"NEG"}
    # Sorted by path, so Step 1's first-appearance CONTROL/CASE order is repeatable.
    assert list(df["mzml_file"]) == sorted(df["mzml_file"])


def test_scan_project_mzmls_include_exclude_and_readiness(tmp_path):
    raw = tmp_path / "raw_data"
    _disk_project(raw, "jgi", PROJECT_JGI)
    _disk_project(raw, "egsb", PROJECT_EB)
    df, _ = scan_project_mzmls(str(raw), exclude={PROJECT_JGI})
    assert set(df["parent_dir"]) == {PROJECT_EB}
    df, _ = scan_project_mzmls(str(raw), include=[PROJECT_JGI])
    assert set(df["parent_dir"]) == {PROJECT_JGI}

    pending = raw / "jgi" / PROJECT_JGI / "pending.raw"
    pending.write_text("")
    _, not_ready = scan_project_mzmls(str(raw), converted_subdirs=["jgi", "egsb"])
    assert not_ready == {PROJECT_JGI: "1 of 19 .raw files in jgi not converted yet"}
    _, not_ready = scan_project_mzmls(str(raw), converted_subdirs=["egsb"])  # jgi not converted here
    assert not_ready == {}
    (raw / "jgi" / PROJECT_JGI / "pending.failed").write_text("")  # a failed conversion is final
    assert scan_project_mzmls(str(raw), converted_subdirs=["jgi"])[1] == {}
    (raw / "jgi" / PROJECT_JGI / "stale.progress").write_text("")  # stale .progress next to .h5 is ignored
    assert scan_project_mzmls(str(raw), converted_subdirs=["jgi"])[1] == {}


def test_step1_disk_creates_inputs_without_reading_lims_files(tmp_path):
    ctx = _ctx(tmp_path, pd.DataFrame(), source="disk")
    del ctx.lims.tables["lcmsrun_plus"]  # disk discovery must not need it
    raw = tmp_path / "raw_data"
    _disk_project(raw, "jgi", PROJECT_JGI)
    inserted = update_new_untargeted_tasks(ctx)
    assert list(inserted["parent_dir"]) == [PROJECT_JGI]
    row = ctx.lims.get_table("untargeted_tasks").iloc[0]
    assert row["num_pos_files"] == 6 and row["num_neg_files"] == 6
    task = PolarityTask(ctx.output_dir, PROJECT_JGI, "positive")
    assert len(task.path("filelist").read_text().split()) == 6
    assert len(pd.read_csv(task.path("metadata"), sep="\t")) == 9


@pytest.mark.parametrize("case", ["too_new", "no_ms2", "opt_out", "already_tracked", "unconverted"])
def test_step1_disk_skips_ineligible_projects(tmp_path, case):
    ctx = _ctx(tmp_path, pd.DataFrame(), source="disk")
    raw = tmp_path / "raw_data"
    pdir = raw / "jgi" / PROJECT_JGI
    _disk_project(raw, "jgi", PROJECT_JGI, epoch=NOW - 600 if case == "too_new" else OLD)
    if case == "no_ms2":
        for f in pdir.glob("*.mzML"):
            f.rename(f.with_name(f.name.replace("_MS2_", "_MS1_")))
    if case == "opt_out":
        (pdir / "NO_UNTARGETED.TXT").write_text("")
    if case == "already_tracked":
        ctx.lims.tables["untargeted_tasks"] = pd.DataFrame({"parent_dir": [PROJECT_JGI]})
    if case == "unconverted":
        (pdir / "late_sample.raw").write_text("")
    assert update_new_untargeted_tasks(ctx) is None
    assert not list((tmp_path / "untargeted_tasks").iterdir())


def test_step1_disk_unconverted_project_is_picked_up_once_converted(tmp_path):
    ctx = _ctx(tmp_path, pd.DataFrame(), source="disk")
    raw = tmp_path / "raw_data"
    _disk_project(raw, "egsb", PROJECT_EB, polarities=("NEG",))
    pending = raw / "egsb" / PROJECT_EB / "late_sample.raw"
    pending.write_text("")
    assert update_new_untargeted_tasks(ctx) is None
    pending.with_suffix(".h5").write_text("")
    assert list(update_new_untargeted_tasks(ctx)["parent_dir"]) == [PROJECT_EB]


def test_step1_disk_direct_input_and_force_reprocess(tmp_path):
    raw = tmp_path / "raw_data"
    tasks = pd.DataFrame({"parent_dir": [PROJECT_JGI]})
    ctx = _ctx(tmp_path, pd.DataFrame(), tasks=tasks, source="disk", direct_input=[PROJECT_JGI])
    _disk_project(raw, "jgi", PROJECT_JGI)
    _disk_project(raw, "egsb", PROJECT_EB)
    assert update_new_untargeted_tasks(ctx) is None  # tracked, and no --force_reprocess
    ctx.force_reprocess = True
    assert list(update_new_untargeted_tasks(ctx)["parent_dir"]) == [PROJECT_JGI]
    ctx.direct_input = ["not_on_disk"]
    assert update_new_untargeted_tasks(ctx) is None
