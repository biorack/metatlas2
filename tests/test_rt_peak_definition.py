"""Tests for measured RT / m/z and per-step run exclusion in ``database_interact``.

Measured RT / m/z everywhere = ``utils.measured_rt_mz``: the mean per-run apex RT /
intensity-weighted m/z centroid over the 3 runs with the highest peak heights.

* summary: ``load_and_filter_for_summary`` computes them from the ``id_sheet`` runs;
  ``summary_for_step`` recomputes them for another step's runs.
* GUI: ``load_and_filter_for_gui`` drops ``gui``-excluded runs; ``_transfer_curation``
  recomputes measured values within the transferred bounds.
* creation: ``create_manual_curation_obj`` uses only ``gui`` runs for its calculations.
"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

import metatlas2.shared_tools.database_interact as dbi
from metatlas2.shared_tools.workflow_objects import AtlasCategory, ExperimentalData

UID = "uid-1"
RTS = [1.0, 1.1, 1.2, 1.3, 1.4]
TYPES = {"blank.h5": "injbl", "a.h5": "experimental", "b.h5": "experimental",
         "c.h5": "experimental", "d.h5": "experimental"}


@pytest.fixture
def file_types(monkeypatch):
    monkeypatch.setattr(dbi, "_file_type_from_filename", lambda f: TYPES.get(f, ""))


def _ms1_runs(runs):
    """runs: list of (filename, apex_index, apex_height, mz)."""
    rows = []
    for fname, apex_idx, height, mz in runs:
        ints = [1.0] * len(RTS)
        ints[apex_idx] = height
        rows.append({"mz_rt_uid": UID, "inchi_key": "K", "adduct": "[M+H]+", "filename": fname,
                     "spec_rts": RTS, "spec_ints": ints, "spec_mzs": [mz] * len(RTS)})
    return pd.DataFrame(rows)


def _curation_df(**overrides) -> pd.DataFrame:
    row = {
        "mz_rt_uid": UID, "compound_uid": "c1", "label": "cmpd", "inchi_key": "K",
        "adduct": "[M+H]+", "atlas_mz": 100.0, "atlas_rt_peak": 1.1,
        "mz": 100.0, "mz_error": 0.0,
        "rt_peak": 1.2, "rt_min": 1.0, "rt_max": 1.4, "rt_error": 0.1,
        "ms1_notes": "", "ms2_notes": "", "other_notes": "", "analyst_notes": "",
        "identification_notes": "",
    }
    row.update(overrides)
    return pd.DataFrame([row])


def _summary(ms1_df, exclude=None):
    """Summary object after the measured-value part of load_and_filter_for_summary."""
    obj = SimpleNamespace(
        experimental_data=ExperimentalData(ms1_df=ms1_df, ms1_df_full_range=ms1_df,
                                           curation_df=_curation_df()),
        per_file_metrics_df=None,
        best_ms1_metrics_df=None,
        ta=SimpleNamespace(params={"exclude_lcmsruns": exclude or {}}),
    )
    dbi._build_per_file_metrics_df(obj)
    obj.best_ms1_metrics_df = dbi._build_best_ms1_metrics_df(
        dbi.per_file_metrics_for_step(obj, "id_sheet"), obj.experimental_data.curation_df)
    obj.experimental_data.curation_df = dbi._merge_best_ms1_metrics_with_curation_df(
        obj.experimental_data.curation_df, obj.best_ms1_metrics_df)
    return obj


def _row(obj):
    return obj.experimental_data.curation_df.iloc[0]


# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------

def test_summary_rt_and_mz_are_top3_means(file_types):
    obj = _summary(_ms1_runs([
        ("a.h5", 0, 1000, 100.0),   # top 1
        ("b.h5", 2, 900, 100.2),    # top 2
        ("c.h5", 4, 800, 100.4),    # top 3
        ("d.h5", 1, 10, 200.0),     # not in top 3
    ]))
    row = _row(obj)
    assert row["rt_peak"] == pytest.approx(1.2)
    assert row["rt_error"] == pytest.approx(1.2 - 1.1)
    assert row["mz"] == pytest.approx(100.2)
    assert row["mz_error"] == pytest.approx(0.2 / 100.0 * 1e6)
    assert row["top3_mz_centroid_avg"] == pytest.approx(100.2)
    assert row["best_ms1_rt"] == pytest.approx(1.0)


def test_summary_uses_all_runs_when_three_or_fewer(file_types):
    row = _row(_summary(_ms1_runs([("a.h5", 0, 1000, 100.0), ("b.h5", 4, 10, 100.4)])))
    assert row["rt_peak"] == pytest.approx(1.2)
    assert row["mz"] == pytest.approx(100.2)


RUNS_WITH_BLANK = [
    ("blank.h5", 0, 5000, 300.0),
    ("a.h5", 2, 1000, 100.0),
    ("b.h5", 4, 900, 100.4),
]


def test_id_sheet_exclusions_applied_to_base_values(file_types):
    row = _row(_summary(_ms1_runs(RUNS_WITH_BLANK), exclude={"id_sheet": ["INJBL"]}))
    assert row["rt_peak"] == pytest.approx(1.3)
    assert row["mz"] == pytest.approx(100.2)
    assert row["best_ms1_file"] == "a.h5"

    row = _row(_summary(_ms1_runs(RUNS_WITH_BLANK)))
    assert row["best_ms1_file"] == "blank.h5"
    assert row["rt_peak"] == pytest.approx(1.2)


def test_summary_for_step_restricts_data_and_recomputes(file_types):
    obj = _summary(_ms1_runs(RUNS_WITH_BLANK), exclude={"id_plots": ["injbl"]})
    base_row = _row(obj)
    view = dbi.summary_for_step(obj, "id_plots")

    for df in (view.experimental_data.ms1_df, view.experimental_data.ms1_df_full_range,
               view.per_file_metrics_df):
        assert sorted(df["filename"]) == ["a.h5", "b.h5"]
    row = _row(view)
    assert row["rt_peak"] == pytest.approx(1.3)
    assert row["best_ms1_file"] == "a.h5"
    assert len(view.experimental_data.curation_df.columns) == len(obj.experimental_data.curation_df.columns)

    # the base object is untouched
    assert len(obj.experimental_data.ms1_df) == 3
    assert _row(obj)["rt_peak"] == pytest.approx(base_row["rt_peak"])
    assert _row(obj)["best_ms1_file"] == "blank.h5"


def test_summary_for_step_without_exclusions_returns_same_object(file_types):
    obj = _summary(_ms1_runs(RUNS_WITH_BLANK), exclude={"id_plots": None})
    assert dbi.summary_for_step(obj, "id_plots") is obj
    assert dbi.summary_for_step(obj, "unknown_step") is obj


def test_exclude_runs_for_step(file_types):
    df = _ms1_runs(RUNS_WITH_BLANK)
    params = {"exclude_lcmsruns": {"data_sheets": ["InjBl"], "gui": []}}
    assert sorted(dbi.exclude_runs_for_step(df, params, "data_sheets")["filename"]) == ["a.h5", "b.h5"]
    assert len(dbi.exclude_runs_for_step(df, params, "gui")) == 3
    assert len(dbi.exclude_runs_for_step(df, {}, "data_sheets")) == 3
    assert dbi.exclude_runs_for_step(pd.DataFrame(), params, "data_sheets").empty


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

def _gui_obj(ms1_df, curation_df, params):
    mzrt = SimpleNamespace(rt_peak=0.0, rt_min=0.0, rt_max=0.0)
    return SimpleNamespace(
        ta=SimpleNamespace(atlas_category=AtlasCategory.REF, params=params),
        override_parameters={},
        polarity="positive",
        rt_alignment_number=0,
        analysis_number=0,
        paths={"project_db_path": "unused"},
        experimental_data=ExperimentalData(ms1_df=ms1_df, ms2_df=ms1_df[["mz_rt_uid", "filename"]].copy(),
                                           curation_df=curation_df),
        auto_ided_atlas_obj=SimpleNamespace(compound_mzrts={UID: mzrt}),
    ), mzrt


def _fake_conn_returning(df):
    conn = MagicMock()
    conn.execute.return_value.df.return_value = df

    @contextmanager
    def _fake_conn(*_a, **_k):
        yield conn
    return _fake_conn


# Two runs: a.h5 apex 1.0 (900); b.h5 apex 1.4 (50), and 10 elsewhere.
TRANSFER_RUNS = [("a.h5", 0, 900, 100.0), ("b.h5", 4, 50, 100.4)]


@pytest.mark.parametrize("src_rt_min,src_rt_max,expected_rt", [
    (1.0, 1.4, (1.0 + 1.4) / 2),
    (1.15, 1.45, (1.2 + 1.4) / 2),   # a.h5's in-window apex is its first point (1.2)
])
def test_transfer_recomputes_measured_values_within_transferred_bounds(
    file_types, src_rt_min, src_rt_max, expected_rt
):
    # Source (ISTD) row carries bogus measured values that must NOT be copied over.
    source_df = _curation_df(rt_peak=9.99, mz=999.0, rt_min=src_rt_min, rt_max=src_rt_max,
                             ms2_notes="good", ms1_notes="keep")
    current_df = _curation_df(rt_peak=0.0, rt_min=0.0, rt_max=0.0)
    obj, mzrt = _gui_obj(_ms1_runs(TRANSFER_RUNS), current_df, {})

    with patch.object(dbi, "get_db_connection", _fake_conn_returning(source_df)):
        dbi._transfer_curation(obj, type="ISTD")

    row = _row(obj)
    assert row["rt_min"] == pytest.approx(src_rt_min)
    assert row["rt_max"] == pytest.approx(src_rt_max)
    assert row["rt_peak"] == pytest.approx(expected_rt)
    assert row["rt_error"] == pytest.approx(expected_rt - 1.1)
    assert 100.0 <= row["mz"] <= 100.4
    assert mzrt.rt_peak == pytest.approx(expected_rt)


def test_gui_load_drops_excluded_runs(file_types):
    ms1 = _ms1_runs(RUNS_WITH_BLANK)
    obj, _ = _gui_obj(ms1, _curation_df(), {"exclude_lcmsruns": {"gui": ["injbl"]}})
    obj.auto_ided_atlas_obj.compound_mzrts = {}
    with patch.object(dbi, "_load_data_from_db"), \
         patch.object(dbi, "_apply_override_ms_filters"), \
         patch.object(dbi, "_transfer_curation"):
        dbi.load_and_filter_for_gui(obj)
    assert sorted(obj.experimental_data.ms1_df["filename"]) == ["a.h5", "b.h5"]
    assert sorted(obj.experimental_data.ms2_df["filename"]) == ["a.h5", "b.h5"]


# ---------------------------------------------------------------------------
# curation container creation
# ---------------------------------------------------------------------------

def test_creation_uses_only_gui_runs_but_keeps_full_ms1(file_types):
    import metatlas2.targeted.create_curation_container as ccc

    ms1 = _ms1_runs(RUNS_WITH_BLANK)
    ms1["in_feature"] = [[True] * len(RTS)] * len(ms1)
    atlas_df = pd.DataFrame([{"mz_rt_uid": UID, "mz": 100.0, "rt_peak": 1.2,
                              "rt_min": 1.0, "rt_max": 1.4, "label": "cmpd"}])
    atlas = MagicMock()
    atlas.to_dataframe.return_value = atlas_df
    obj = SimpleNamespace(
        auto_ided_atlas_obj=atlas,
        experimental_data=ExperimentalData(ms1_df=ms1),
        paths={"main_db_path": ""},
        ta=SimpleNamespace(params={"exclude_lcmsruns": {"gui": ["injbl"]},
                                   "suggested_min_conf": None}),
    )
    with patch.object(ccc, "_build_isomer_dict", return_value={}), \
         patch.object(dbi, "enrich_atlas_df_with_compound_metadata", side_effect=lambda df, _p: df):
        ccc.create_manual_curation_obj(obj)

    row = obj.experimental_data.curation_df.iloc[0]
    # blank (apex 1.0, height 5000) is ignored: a.h5 apex 1.2, b.h5 apex 1.4
    assert row["rt_peak"] == pytest.approx(1.3)
    assert len(obj.experimental_data.ms1_df) == 3
