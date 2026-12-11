"""Tests for metatlas2/shared_tools/pytables_guard.py.

A crafted HDF5 attribute must not run code when a file is read through
:func:`_load_h5_table`, and ordinary pickled attributes must still load.
A crafted object column in a pandas "fixed"-format file must not run code either.
"""

from __future__ import annotations

import builtins
import pickle
import subprocess
import sys
import warnings
from unittest.mock import MagicMock

import pandas as pd
import pytest
import tables
import tables.atom
import tables.attributeset

from metatlas2.shared_tools import extract_data_from_h5
from metatlas2.shared_tools.extract_data_from_h5 import _load_h5_table
from conftest import write_synthetic_h5

_FLAG = "_metatlas2_pytables_payload_ran"


class _Payload:
    """Pickles to a call that sets a flag on ``builtins`` when unpickled."""

    def __reduce__(self):
        return (exec, (f"import builtins; builtins.{_FLAG} = True",))


@pytest.fixture()
def crafted_h5(tmp_path):
    path = tmp_path / "crafted_POS_Run001.h5"
    write_synthetic_h5(path, ms1_pos_rows=[{"mz": 100.0, "rt": 1.0, "i": 1e5}])
    with tables.open_file(str(path), mode="a") as h5:
        h5.root.ms1_pos._v_attrs.payload = _Payload()  # PyTables pickles it on write
        h5.root.ms1_pos._v_attrs.plain = [("a", 1), {"k": 2.5}]
    yield path
    if hasattr(builtins, _FLAG):
        delattr(builtins, _FLAG)


def test_crafted_attribute_does_not_run_when_table_is_loaded(crafted_h5):
    df = _load_h5_table(str(crafted_h5), "ms1_pos")

    assert len(df) == 1
    assert not hasattr(builtins, _FLAG)


def test_crafted_attribute_is_returned_as_bytes_and_plain_attribute_loads(crafted_h5):
    with tables.open_file(str(crafted_h5)) as h5:
        attrs = h5.root.ms1_pos._v_attrs
        assert isinstance(attrs.payload, bytes)
        assert attrs.plain == [("a", 1), {"k": 2.5}]
    assert not hasattr(builtins, _FLAG)


def test_payload_runs_without_the_guard(crafted_h5, monkeypatch):
    """Control: proves the crafted file really exploits PyTables, so the tests above mean something."""
    monkeypatch.setattr(tables.attributeset, "pickle", pickle)

    _load_h5_table(str(crafted_h5), "ms1_pos")

    assert getattr(builtins, _FLAG) is True


def test_host_side_converter_does_not_import_pytables():
    code = "import sys, metatlas2.ingest.conversion; sys.exit('tables' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


# ---------------------------------------------------------------------------
# Second unpickling path: object-typed VLArrays (tables.atom.ObjectAtom).
# pandas stores object columns this way in "fixed"-format files, so a crafted
# file can carry a payload in its data rather than in an attribute.
# ---------------------------------------------------------------------------


@pytest.fixture()
def crafted_fixed_format_h5(tmp_path):
    path = tmp_path / "crafted_fixed_POS_Run001.h5"
    df = pd.DataFrame({"mz": [100.0], "rt": [1.0], "i": [1e5], "payload": [_Payload()]})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", pd.errors.PerformanceWarning)
        df.to_hdf(path, key="ms1_pos", format="fixed")  # object column -> ObjectAtom VLArray
    yield path
    if hasattr(builtins, _FLAG):
        delattr(builtins, _FLAG)


def test_crafted_object_column_does_not_run_and_file_is_skipped(crafted_fixed_format_h5, monkeypatch):
    mock_logger = MagicMock()
    monkeypatch.setattr(extract_data_from_h5, "logger", mock_logger)

    df = _load_h5_table(str(crafted_fixed_format_h5), "ms1_pos")

    assert df.empty
    assert not hasattr(builtins, _FLAG)
    mock_logger.warning.assert_called_once()
    assert "Refusing to read key ms1_pos" in mock_logger.warning.call_args.args[0]


def test_object_column_payload_runs_without_the_guard(crafted_fixed_format_h5, monkeypatch):
    """Control: proves the fixed-format file really exploits ObjectAtom, so the test above means something."""
    monkeypatch.setattr(tables.atom, "pickle", pickle)

    _load_h5_table(str(crafted_fixed_format_h5), "ms1_pos")

    assert getattr(builtins, _FLAG) is True
