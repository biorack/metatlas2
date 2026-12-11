"""Unit tests for metatlas2/shared_tools/load_tools.py.

Tested functions
----------------
* :func:`load_atlas_input` — CSV/TSV loading, column defaults, and rt_peak sort
  order (including the special-case anchor compound that must always be first,
  and the labeled-before-unlabeled rule for ISTD/QC atlases).
* :func:`_inchi_key_prefix` — InChI-key prefix extraction helper.
"""

from __future__ import annotations

import pandas as pd
import pytest

import metatlas2.shared_tools.load_tools as ldt

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ANCHOR_INCHI_KEY = "LCMZECCEEOQWLQ-UHFFFAOYSA-N"
_OTHER_INCHI_KEY  = "AAAABBBBCCCCDD-UHFFFAOYSA-N"

# A pair of InChI keys that share the same prefix (UGQMRVRMYYASKQ) —
# mimicking a labeled / unlabeled isotopologue pair.
_LABELED_IK   = "UGQMRVRMYYASKQ-KQYNXXCUSA-N"   # 13C-labeled version
_UNLABELED_IK = "UGQMRVRMYYASKQ-SHKQESLVSA-N"   # unlabeled version

_REQUIRED_COLS = ["inchi_key", "label", "rt_peak", "mz", "adduct"]


def _make_tsv(rows: list[dict]) -> str:
    """Return a TSV string from a list of row dicts."""
    if not rows:
        return ""
    header = "\t".join(rows[0].keys())
    body   = "\n".join("\t".join(str(r[k]) for k in rows[0]) for r in rows)
    return header + "\n" + body


def _write_tmp(tmp_path, content: str, suffix: str = ".tsv") -> str:
    p = tmp_path / f"atlas{suffix}"
    p.write_text(content)
    return str(p)


def _base_row(
    inchi_key: str,
    label: str,
    rt_peak: float,
    idx: int = 0,
) -> dict:
    return {
        "inchi_key":     inchi_key,
        "label": label,
        "rt_peak":       rt_peak,
        "mz":            100.0 + idx,
        "adduct":        "[M+H]+",
    }


# ---------------------------------------------------------------------------
# TestInchiKeyPrefix
# ---------------------------------------------------------------------------

class TestInchiKeyPrefix:
    def test_standard_key(self):
        assert ldt._inchi_key_prefix("UGQMRVRMYYASKQ-KQYNXXCUSA-N") == "UGQMRVRMYYASKQ"

    def test_empty_string(self):
        assert ldt._inchi_key_prefix("") == ""

    def test_no_dash(self):
        assert ldt._inchi_key_prefix("ABCDEFGHIJKLMN") == "ABCDEFGHIJKLMN"


# ---------------------------------------------------------------------------
# TestLoadAtlasInputSorting  (REF / no category — original behaviour)
# ---------------------------------------------------------------------------

class TestLoadAtlasInputSorting:
    """Verify that load_atlas_input sorts by rt_peak ascending and that the
    anchor compound (LCMZECCEEOQWLQ-UHFFFAOYSA-N) is always placed first."""

    def _base_rows(self, rt_peaks: list[float], inchi_keys: list[str]) -> list[dict]:
        assert len(rt_peaks) == len(inchi_keys)
        return [
            _base_row(ik, f"cpd_{i}", rt, idx=i)
            for i, (rt, ik) in enumerate(zip(rt_peaks, inchi_keys))
        ]

    def test_sorts_ascending_by_rt_peak_no_anchor(self, tmp_path):
        """Without the anchor compound, rows are sorted ascending by rt_peak."""
        rows = self._base_rows(
            rt_peaks   =[3.0, 1.0, 2.0],
            inchi_keys =[_OTHER_INCHI_KEY] * 3,
        )
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path)
        assert list(df["rt_peak"]) == [1.0, 2.0, 3.0]

    def test_anchor_first_when_not_lowest_rt(self, tmp_path):
        """Anchor compound with a high rt_peak must still appear first."""
        rows = self._base_rows(
            rt_peaks   =[0.5, 0.8, 5.0],
            inchi_keys =[_OTHER_INCHI_KEY, _OTHER_INCHI_KEY, _ANCHOR_INCHI_KEY],
        )
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path)
        assert df.iloc[0]["inchi_key"] == _ANCHOR_INCHI_KEY

    def test_anchor_first_when_lowest_rt(self, tmp_path):
        """Anchor compound with the lowest rt_peak is still first (no regression)."""
        rows = self._base_rows(
            rt_peaks   =[0.1, 2.0, 3.0],
            inchi_keys =[_ANCHOR_INCHI_KEY, _OTHER_INCHI_KEY, _OTHER_INCHI_KEY],
        )
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path)
        assert df.iloc[0]["inchi_key"] == _ANCHOR_INCHI_KEY

    def test_non_anchor_rows_sorted_after_anchor(self, tmp_path):
        """After the anchor, remaining rows are sorted ascending by rt_peak."""
        rows = self._base_rows(
            rt_peaks   =[3.0, 1.0, 9.0, 0.5],
            inchi_keys =[
                _OTHER_INCHI_KEY,
                _OTHER_INCHI_KEY,
                _ANCHOR_INCHI_KEY,
                _OTHER_INCHI_KEY,
            ],
        )
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path)
        assert df.iloc[0]["inchi_key"] == _ANCHOR_INCHI_KEY
        assert list(df["rt_peak"][1:]) == [0.5, 1.0, 3.0]

    def test_no_sort_priority_column_in_output(self, tmp_path):
        """The internal _sort_priority helper column must not leak into output."""
        rows = self._base_rows(
            rt_peaks   =[2.0, 1.0],
            inchi_keys =[_OTHER_INCHI_KEY, _ANCHOR_INCHI_KEY],
        )
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path)
        for col in df.columns:
            assert not col.startswith("_"), f"Internal column leaked: {col}"

    def test_index_is_reset_after_sort(self, tmp_path):
        """DataFrame index must be 0-based after sorting."""
        rows = self._base_rows(
            rt_peaks   =[3.0, 1.0, 2.0],
            inchi_keys =[_OTHER_INCHI_KEY] * 3,
        )
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path)
        assert list(df.index) == list(range(len(df)))


# ---------------------------------------------------------------------------
# TestLoadAtlasInputLabeledFirst  (ISTD / QC category)
# ---------------------------------------------------------------------------

class TestLoadAtlasInputLabeledFirst:
    """Verify the labeled-before-unlabeled rule for ISTD and QC atlases.

    When two rows share the same InChI-key prefix AND the same rt_peak, the
    row whose compound_name contains an isotope-label string (e.g. '13C',
    '15N') must appear before the unlabeled row.
    """

    def _make_pair(
        self,
        rt_peak: float,
        labeled_first_in_file: bool = False,
    ) -> list[dict]:
        """Return a (labeled, unlabeled) or (unlabeled, labeled) pair at rt_peak."""
        labeled = _base_row(_LABELED_IK,   "Compound 13C-labeled", rt_peak, idx=0)
        unlabeled = _base_row(_UNLABELED_IK, "Compound unlabeled",   rt_peak, idx=1)
        return [labeled, unlabeled] if labeled_first_in_file else [unlabeled, labeled]

    # --- ISTD category ---

    def test_istd_labeled_before_unlabeled_when_unlabeled_first_in_file(self, tmp_path):
        rows = self._make_pair(rt_peak=2.0, labeled_first_in_file=False)
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path, atlas_category="ISTD")
        assert df.iloc[0]["inchi_key"] == _LABELED_IK
        assert df.iloc[1]["inchi_key"] == _UNLABELED_IK

    def test_istd_labeled_before_unlabeled_when_labeled_first_in_file(self, tmp_path):
        """Order is preserved when labeled is already first."""
        rows = self._make_pair(rt_peak=2.0, labeled_first_in_file=True)
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path, atlas_category="ISTD")
        assert df.iloc[0]["inchi_key"] == _LABELED_IK
        assert df.iloc[1]["inchi_key"] == _UNLABELED_IK

    def test_qc_labeled_before_unlabeled(self, tmp_path):
        """Same rule applies for QC category."""
        rows = self._make_pair(rt_peak=1.5, labeled_first_in_file=False)
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path, atlas_category="QC")
        assert df.iloc[0]["inchi_key"] == _LABELED_IK

    def test_ref_category_does_not_apply_labeled_rule(self, tmp_path):
        """For REF atlases the labeled-first rule must NOT be applied."""
        rows = self._make_pair(rt_peak=2.0, labeled_first_in_file=False)
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path, atlas_category="REF")
        # Without the rule, file order is preserved after rt_peak sort (both same RT)
        # — the unlabeled row was first in the file so it stays first.
        assert df.iloc[0]["inchi_key"] == _UNLABELED_IK

    def test_no_category_does_not_apply_labeled_rule(self, tmp_path):
        """When atlas_category is None the labeled-first rule must NOT be applied."""
        rows = self._make_pair(rt_peak=2.0, labeled_first_in_file=False)
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path, atlas_category=None)
        assert df.iloc[0]["inchi_key"] == _UNLABELED_IK

    def test_15n_label_string_triggers_rule(self, tmp_path):
        """'15N' in compound_name is also recognised as a label."""
        labeled   = _base_row(_LABELED_IK,   "Compound 15N-labeled", 3.0, idx=0)
        unlabeled = _base_row(_UNLABELED_IK, "Compound unlabeled",   3.0, idx=1)
        rows = [unlabeled, labeled]  # unlabeled first in file
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path, atlas_category="ISTD")
        assert df.iloc[0]["inchi_key"] == _LABELED_IK

    def test_anchor_still_first_with_labeled_rule(self, tmp_path):
        """Anchor compound remains first even when labeled-first rule is active."""
        anchor  = _base_row(_ANCHOR_INCHI_KEY, "Anchor compound", 9.0, idx=0)
        labeled   = _base_row(_LABELED_IK,   "Compound 13C-labeled", 2.0, idx=1)
        unlabeled = _base_row(_UNLABELED_IK, "Compound unlabeled",   2.0, idx=2)
        rows = [unlabeled, labeled, anchor]
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path, atlas_category="ISTD")
        assert df.iloc[0]["inchi_key"] == _ANCHOR_INCHI_KEY
        assert df.iloc[1]["inchi_key"] == _LABELED_IK
        assert df.iloc[2]["inchi_key"] == _UNLABELED_IK

    def test_different_rt_peaks_not_reordered(self, tmp_path):
        """Labeled/unlabeled pairs at DIFFERENT rt_peaks are NOT reordered."""
        labeled   = _base_row(_LABELED_IK,   "Compound 13C-labeled", 5.0, idx=0)
        unlabeled = _base_row(_UNLABELED_IK, "Compound unlabeled",   2.0, idx=1)
        rows = [labeled, unlabeled]
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path, atlas_category="ISTD")
        # Different rt_peaks → sorted by rt_peak ascending; unlabeled (2.0) comes first
        assert df.iloc[0]["inchi_key"] == _UNLABELED_IK
        assert df.iloc[1]["inchi_key"] == _LABELED_IK

    def test_no_internal_columns_leaked_with_labeled_rule(self, tmp_path):
        """No internal helper columns must appear in the output DataFrame."""
        rows = self._make_pair(rt_peak=2.0, labeled_first_in_file=False)
        path = _write_tmp(tmp_path, _make_tsv(rows))
        df = ldt.load_atlas_input(path, atlas_category="ISTD")
        for col in df.columns:
            assert not col.startswith("_"), f"Internal column leaked: {col}"


# ---------------------------------------------------------------------------
# TestLoadAtlasInputDefaults
# ---------------------------------------------------------------------------

class TestLoadAtlasInputDefaults:
    """Verify that optional columns receive correct default values."""

    def _minimal_tsv(self, tmp_path) -> str:
        rows = [_base_row(_OTHER_INCHI_KEY, "cpd_a", 1.0)]
        return _write_tmp(tmp_path, _make_tsv(rows))

    def test_rt_min_default(self, tmp_path):
        df = ldt.load_atlas_input(self._minimal_tsv(tmp_path))
        assert df.iloc[0]["rt_min"] == pytest.approx(1.0 - 0.5)

    def test_rt_max_default(self, tmp_path):
        df = ldt.load_atlas_input(self._minimal_tsv(tmp_path))
        assert df.iloc[0]["rt_max"] == pytest.approx(1.0 + 0.5)

    def test_mz_tolerance_default(self, tmp_path):
        df = ldt.load_atlas_input(self._minimal_tsv(tmp_path))
        assert df.iloc[0]["mz_tolerance"] == pytest.approx(5.0)

    def test_csv_extension_loaded(self, tmp_path):
        """Files with .csv extension are read as comma-separated."""
        row = _base_row(_OTHER_INCHI_KEY, "cpd_csv", 2.5)
        content = ",".join(row.keys()) + "\n" + ",".join(str(v) for v in row.values())
        path = _write_tmp(tmp_path, content, suffix=".csv")
        df = ldt.load_atlas_input(path)
        assert len(df) == 1
        assert df.iloc[0]["label"] == "cpd_csv"

    def test_missing_required_column_raises(self, tmp_path):
        """A TSV missing a required column must raise ValueError."""
        rows = [{"inchi_key": _OTHER_INCHI_KEY, "label": "cpd_x",
                 "mz": 100.0, "adduct": "[M+H]+"}]  # rt_peak omitted
        path = _write_tmp(tmp_path, _make_tsv(rows))
        with pytest.raises(ValueError, match="rt_peak"):
            ldt.load_atlas_input(path)

    def test_file_not_found_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            ldt.load_atlas_input(str(tmp_path / "nonexistent.tsv"))


class TestCustomAtlasInput:
    def test_missing_inchi_key_column_is_allowed_only_when_requested(self, tmp_path):
        path = _write_tmp(
            tmp_path,
            "label\trt_peak\tmz\tadduct\ncustom compound\t1.5\t123.4\t[M+H]+\n",
        )

        with pytest.raises(ValueError, match="inchi_key"):
            ldt.load_atlas_input(path)

        df = ldt.load_atlas_input(path, allow_missing_inchi_key=True)
        assert df.loc[0, "inchi_key"] == ""
        assert df.loc[0, "label"] == "custom compound"

    def test_blank_keys_do_not_group_unrelated_isotopologues(self, tmp_path):
        path = _write_tmp(
            tmp_path,
            "label\tinchi_key\trt_peak\tmz\tadduct\n"
            "Compound unlabeled\t\t2.0\t100\t[M+H]+\n"
            "Compound 13C-labeled\t\t2.0\t200\t[M+H]+\n",
        )

        df = ldt.load_atlas_input(path, atlas_category="QC", allow_missing_inchi_key=True)
        assert list(df["label"]) == ["Compound unlabeled", "Compound 13C-labeled"]


class TestPortableAtlasSelector:
    """Off NERSC (METATLAS2_PORTABLE=true) the centralized atlas sheet is unavailable."""

    def test_tags_rejected_in_portable_mode(self, monkeypatch):
        monkeypatch.setenv("METATLAS2_PORTABLE", "true")
        with pytest.raises(ValueError, match="cannot access the centralized atlas sheet"):
            ldt.normalize_atlas_selector({"tags": ["EMA"]}, "TEST ATLAS")

    def test_uid_allowed_in_portable_mode(self, monkeypatch):
        monkeypatch.setenv("METATLAS2_PORTABLE", "true")
        assert ldt.normalize_atlas_selector({"uid": "abc"}, "TEST ATLAS") == ([], "abc")

    def test_tags_allowed_on_nersc(self, monkeypatch):
        monkeypatch.delenv("METATLAS2_PORTABLE", raising=False)
        assert ldt.normalize_atlas_selector({"tags": ["EMA"]}, "TEST ATLAS") == (["EMA"], None)


class TestAtlasTagSelector:
    def test_flat_list_is_one_and_group(self):
        assert ldt.normalize_atlas_tags("EMA") == ["EMA"]
        assert ldt.normalize_atlas_tags([" EMA", "production", "EMA"]) == ["EMA", "production"]
        assert ldt.normalize_atlas_tags([["EMA", "production"]]) == ["EMA", "production"]
        assert ldt.atlas_tag_groups(["EMA", "production"]) == [["EMA", "production"]]

    def test_list_of_lists_is_or_of_groups(self):
        assert ldt.normalize_atlas_tags([["ProtAA"], ["COCONUT"], ["ProtAA"]]) == [["ProtAA"], ["COCONUT"]]
        assert ldt.normalize_atlas_tags([["EMA", "production"], ["ProtAA"]]) == [
            ["EMA", "production"], ["ProtAA"]]

    @pytest.mark.parametrize("value", [[[]], ["EMA", ["ProtAA"]], ["*", "EMA"], [""], [[" "]], 5, [["EMA", 1]]])
    def test_invalid_selectors_rejected(self, value):
        with pytest.raises(ValueError):
            ldt.normalize_atlas_tags(value)

    @pytest.mark.parametrize("value", [None, "", " ", [], "*", ["*"], [["*"]]])
    def test_blank_selects_all_rows(self, value):
        assert ldt.normalize_atlas_tags(value) == ["*"]
        assert ldt.selects_all_atlas_rows(value)
        assert ldt.format_atlas_tags(["*"]) == "all rows (no tag filter)"

    def test_blank_tags_in_selector(self, monkeypatch):
        monkeypatch.delenv("METATLAS2_PORTABLE", raising=False)
        assert ldt.normalize_atlas_selector({"tags": None}) == (["*"], None)
        assert ldt.normalize_atlas_selector({"tags": []}) == (["*"], None)
        assert ldt.normalize_atlas_selector({"tags": None, "uid": "abc"}) == ([], "abc")
        assert ldt.normalize_atlas_selector({"tags": [], "uid": "abc"}) == ([], "abc")
        with pytest.raises(ValueError, match="exactly one"):
            ldt.normalize_atlas_selector({})
        with pytest.raises(ValueError, match="cannot be combined"):
            ldt.normalize_atlas_selector({"tags": [["*"], ["EMA"]]})

    def test_key_and_format(self):
        assert ldt.atlas_tags_key(["b", "a"]) == ldt.atlas_tags_key([["a", "b"]]) == (("a", "b"),)
        assert ldt.atlas_tags_key([["y"], ["x"]]) == ldt.atlas_tags_key([["x"], ["y"]])
        assert ldt.atlas_tags_key([]) == ()
        assert ldt.format_atlas_tags(["EMA", "production"]) == "EMA AND production"
        assert ldt.format_atlas_tags([["ProtAA"], ["COCONUT"]]) == "(ProtAA) OR (COCONUT)"


class TestMs2ScanAndMarkerParams:

    @pytest.mark.parametrize("value", [None, 1, 5])
    def test_top_n_scans_accepts_null_or_positive_int(self, value):
        params = ldt._validate_targeted_analysis_params({"ms2_top_n_scans_per_compound_file": value}, "test")
        assert params["ms2_top_n_scans_per_compound_file"] == value

    def test_top_n_scans_defaults_to_keep_all(self):
        assert ldt._validate_targeted_analysis_params({}, "test")["ms2_top_n_scans_per_compound_file"] is None

    @pytest.mark.parametrize("value", [0, -1, True, 2.5, "3"])
    def test_top_n_scans_rejects_invalid(self, value):
        with pytest.raises(ValueError, match="ms2_top_n_scans_per_compound_file"):
            ldt._validate_targeted_analysis_params({"ms2_top_n_scans_per_compound_file": value}, "test")

    def test_old_keep_top_scan_key_is_rejected(self):
        with pytest.raises(ValueError, match="replaced by ms2_top_n_scans_per_compound_file"):
            ldt._validate_targeted_analysis_params({"keep_top_scan_per_compound_file": True}, "test")

    def test_max_markers_default_and_validation(self):
        assert ldt._validate_gui_params({})["gui_max_ms2_markers"] == 500
        assert ldt._validate_gui_params({"gui_max_ms2_markers": 50})["gui_max_ms2_markers"] == 50
        for bad in (0, True, 1.5):
            with pytest.raises(ValueError, match="gui_max_ms2_markers"):
                ldt._validate_gui_params({"gui_max_ms2_markers": bad})


class TestExcludeLcmsruns:
    """Per-step exclude_lcmsruns: blank/omitted steps get DEFAULT_EXCLUDE_LCMSRUNS."""

    def _resolve(self, excl):
        return ldt._validate_targeted_analysis_params({"exclude_lcmsruns": excl}, "test")["exclude_lcmsruns"]

    def _defaults(self, **overrides):
        out = {"data_extraction": [], **{k: list(v) for k, v in ldt.DEFAULT_EXCLUDE_LCMSRUNS.items()}}
        out.update(overrides)
        return out

    def test_missing_setting_gives_all_defaults(self):
        assert ldt._validate_targeted_analysis_params({}, "test")["exclude_lcmsruns"] == self._defaults()

    def test_blank_steps_get_defaults(self):
        # as in the example configs: only data_extraction filled in, other steps blank (null)
        excl = {"data_extraction": ["QC", "NEG"], "gui": None, "id_sheet": None,
                "chromatograms": None, "id_plots": None, "data_sheets": None}
        assert self._resolve(excl) == self._defaults(data_extraction=["QC", "NEG"])

    def test_explicit_lists_override_defaults(self):
        resolved = self._resolve({"id_sheet": ["INJBL"], "data_sheets": []})
        assert resolved["id_sheet"] == ["INJBL"]
        assert resolved["data_sheets"] == []          # explicit empty list excludes nothing
        assert resolved["gui"] == ldt.DEFAULT_EXCLUDE_LCMSRUNS["gui"]

    def test_single_string_is_a_one_item_list(self):
        assert self._resolve({"gui": "injbl"})["gui"] == ["injbl"]

    def test_legacy_list_sets_data_extraction_only(self):
        assert self._resolve(["QC"]) == self._defaults(data_extraction=["QC"])

    def test_defaults_are_not_shared_between_analyses(self):
        a = self._resolve(None)
        a["gui"].append("qc")
        assert self._resolve(None)["gui"] == ldt.DEFAULT_EXCLUDE_LCMSRUNS["gui"]

    def test_unknown_step_is_rejected(self):
        with pytest.raises(ValueError, match="unknown exclude_lcmsruns step"):
            self._resolve({"id_plot": ["injbl"]})

    def test_wrong_type_is_rejected(self):
        with pytest.raises(ValueError, match="must be a dict or list"):
            self._resolve("injbl")
