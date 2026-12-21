"""Adduct spelling: one canonical form, charge carrier first (``[M+H-H2O]+``)."""

from __future__ import annotations

import pytest

from metatlas2.shared_tools import chem_info as ci


@pytest.mark.parametrize("raw,canonical", [
    ("[M-H2O+H]+", "[M+H-H2O]+"),
    ("[M+H-H2O]+", "[M+H-H2O]+"),
    ("[M+H -H2O]+", "[M+H-H2O]+"),
    (" [M-H2O+H]+ ", "[M+H-H2O]+"),
    ("[M-2H2O+H]+", "[M+H-2H2O]+"),
    ("[M-H2O-H]-", "[M-H-H2O]-"),
    ("[M+H]+", "[M+H]+"),
])
def test_normalize_adduct(raw, canonical):
    assert ci.normalize_adduct(raw) == canonical


@pytest.mark.parametrize("value", [None, float("nan")])
def test_normalize_adduct_passes_non_strings_through(value):
    assert ci.normalize_adduct(value) is value


def test_known_adducts_use_canonical_names():
    names = set(ci.load_adducts_dict())
    assert {"[M+H-H2O]+", "[M+H-2H2O]+", "[M-H-H2O]-"} <= names
    assert not {"[M-H2O+H]+", "[M-2H2O+H]+", "[M-H2O-H]-"} & names
    assert not {"[M-H2O+H]+", "[M-H2O-H]-"} & set(ci.DEFAULT_ADDUCTS)


def test_both_spellings_give_the_same_mass_and_mode():
    mass = 180.0634
    assert ci.get_precursor_mz(mass, "[M-H2O+H]+") == ci.get_precursor_mz(mass, "[M+H-H2O]+")
    assert ci.get_precursor_mz(mass, "[M+H-H2O]+") == pytest.approx(mass - 17.003289)
    assert ci.is_positive_mode("[M-H2O+H]+") and not ci.is_positive_mode("[M-H-H2O]-")
    assert ci.valid_adduct("[M-H2O+H]+") and ci.valid_adduct("[M+H-H2O]+")
    assert set(ci.load_selected_adducts(["[M-H2O+H]+"])) == {"[M+H-H2O]+"}
