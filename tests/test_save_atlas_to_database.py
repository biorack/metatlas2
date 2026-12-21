"""Unit tests for :func:`metatlas2.shared_tools.database_interact.save_atlas_to_database`.

Each test uses temporary DuckDB files, so no production database is touched.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import metatlas2.shared_tools.database_interact as dbi
from conftest import _make_atlas, _make_compound_mzrt


def _main_db(tmp_path: Path, compound_uids: list[str]) -> str:
    """Create a main DB whose compounds table holds *compound_uids*."""
    db_path = str(tmp_path / "main.duckdb")
    dbi.create_metatlas_database(db_path, overwrite=True)
    if compound_uids:
        with dbi.get_db_connection(db_path) as conn:
            conn.executemany(
                "INSERT INTO compounds (compound_uid, label, inchi_key) VALUES (?, ?, ?)",
                [(uid, f"cmp{i}", f"KEY{i}") for i, uid in enumerate(compound_uids)],
            )
    return db_path


def _project_db(tmp_path: Path) -> str:
    db_path = str(tmp_path / "project.duckdb")
    with dbi.get_db_connection(db_path) as conn:
        dbi._create_database_tables(conn, db_type="project")
    return db_path


def _compounds(n: int) -> list:
    return [
        _make_compound_mzrt(mz=100.0 + i, rt_peak=1.0 + i, rt_min=0.5 + i, rt_max=1.5 + i,
                            label=f"cmp{i}", inchi_key=f"KEY{i}")
        for i in range(n)
    ]


def _rows(db_path: str, sql: str) -> list[tuple]:
    with dbi.get_db_connection(db_path, read_only=True) as conn:
        return conn.execute(sql).fetchall()


def test_saves_atlas_mzrts_and_associations_in_order(tmp_path):
    compounds = _compounds(5)
    atlas = _make_atlas(compounds)
    db_path = _main_db(tmp_path, [c.compound_uid for c in compounds])

    dbi.save_atlas_to_database(atlas, db_path)

    assert _rows(db_path, "SELECT atlas_uid, atlas_name, polarity, atlas_category FROM atlases") == [
        (atlas.atlas_uid, "EMA", "POS", "REF")
    ]
    mzrts = _rows(db_path, """
        SELECT mz_rt_uid, atlas_uid, association_order, compound_uid, label, adduct,
               rt_peak, rt_min, rt_max, mz, mz_tolerance
        FROM compound_mzrt ORDER BY association_order""")
    assert mzrts == [
        (c.mz_rt_uid, atlas.atlas_uid, i, c.compound_uid, c.label, c.adduct, c.rt_peak,
         c.rt_min, c.rt_max, pytest.approx(c.mz), c.mz_tolerance)
        for i, c in enumerate(compounds)
    ]


def test_compound_mzrt_schema_has_no_duplicated_columns(tmp_path):
    """InChIKey, chromatography, polarity, source and provenance come from compounds/atlases."""
    db_path = _main_db(tmp_path, [])
    cols = tuple(r[1] for r in _rows(db_path, "PRAGMA table_info('compound_mzrt')"))
    assert cols == dbi.COMPOUND_MZRT_COLUMNS
    assert not {"inchi_key", "chromatography", "polarity", "source", "created_by", "created_date"} & set(cols)
    tables = {t for (t,) in _rows(db_path, "SELECT table_name FROM information_schema.tables")}
    assert "atlas_compound_associations" not in tables


def test_loaded_atlas_takes_identity_from_compounds_and_atlas(tmp_path):
    compounds = _compounds(3)
    atlas = _make_atlas(compounds)
    db_path = _main_db(tmp_path, [c.compound_uid for c in compounds])
    dbi.save_atlas_to_database(atlas, db_path)

    df = dbi.get_atlas_compounds_table(db_path, atlas.atlas_uid)

    assert df["mz_rt_uid"].tolist() == [c.mz_rt_uid for c in compounds]
    assert df["inchi_key"].tolist() == ["KEY0", "KEY1", "KEY2"]
    assert set(df["polarity"]) == {"POS"} and set(df["chromatography"]) == {"HILICZ"}


def test_mzrt_rows_of_another_atlas_are_rejected(tmp_path):
    compounds = _compounds(4)
    db_path = _main_db(tmp_path, [c.compound_uid for c in compounds])
    first = _make_atlas(compounds[:3])
    dbi.save_atlas_to_database(first, db_path)

    second = _make_atlas([compounds[3], *compounds[:3]], atlas_name="second")
    with pytest.raises(ValueError, match="already belong to another atlas"):
        dbi.save_atlas_to_database(second, db_path)

    assert _rows(db_path, "SELECT atlas_uid FROM atlases") == [(first.atlas_uid,)]
    assert _rows(db_path, "SELECT count(*) FROM compound_mzrt") == [(3,)]


def test_resaving_same_atlas_writes_nothing(tmp_path):
    compounds = _compounds(3)
    atlas = _make_atlas(compounds)
    db_path = _main_db(tmp_path, [c.compound_uid for c in compounds])

    dbi.save_atlas_to_database(atlas, db_path)
    dbi.save_atlas_to_database(atlas, db_path)

    assert _rows(db_path, "SELECT count(*) FROM atlases") == [(1,)]
    assert _rows(db_path, "SELECT count(*) FROM compound_mzrt") == [(3,)]


def test_missing_compound_raises_and_writes_nothing(tmp_path):
    compounds = _compounds(3)
    db_path = _main_db(tmp_path, [c.compound_uid for c in compounds[:2]])

    with pytest.raises(ValueError, match="don't exist"):
        dbi.save_atlas_to_database(_make_atlas(compounds), db_path)

    assert _rows(db_path, "SELECT count(*) FROM atlases") == [(0,)]
    assert _rows(db_path, "SELECT count(*) FROM compound_mzrt") == [(0,)]


def test_project_atlas_verified_against_main_db(tmp_path):
    compounds = _compounds(3)
    main_db = _main_db(tmp_path, [c.compound_uid for c in compounds])
    project_db = _project_db(tmp_path)

    dbi.save_atlas_to_database(_make_atlas(compounds), project_db, main_db)

    assert _rows(project_db, "SELECT count(*) FROM compound_mzrt") == [(3,)]
    assert _rows(main_db, "SELECT count(*) FROM compound_mzrt") == [(0,)]
    df = dbi.get_atlas_compounds_table(project_db, atlas_uid := _rows(project_db, "SELECT atlas_uid FROM atlases")[0][0], main_db)
    assert df["inchi_key"].tolist() == ["KEY0", "KEY1", "KEY2"] and set(df["atlas_uid"]) == {atlas_uid}


def test_null_and_nan_fields_round_trip(tmp_path):
    compound = _make_compound_mzrt(mz=100.0, rt_peak=float("nan"), rt_min=0.5, rt_max=1.5)
    compound.identification_notes = None
    db_path = _main_db(tmp_path, [compound.compound_uid])

    dbi.save_atlas_to_database(_make_atlas([compound]), db_path)

    ((rt_peak, notes, prev),) = _rows(db_path, "SELECT rt_peak, identification_notes, prev_mz_rt_uid FROM compound_mzrt")
    assert rt_peak is not None and rt_peak != rt_peak  # NaN stays NaN, not NULL
    assert notes is None and prev is None


def test_mixed_type_column_falls_back_to_row_inserts(tmp_path):
    """A NaN float among string values can't be one pyarrow type; DuckDB still casts it."""
    compounds = _compounds(2)
    compounds[0].identification_notes = "broad peak"
    compounds[1].identification_notes = float("nan")
    db_path = _main_db(tmp_path, [c.compound_uid for c in compounds])

    dbi.save_atlas_to_database(_make_atlas(compounds), db_path)

    assert _rows(db_path, "SELECT identification_notes FROM compound_mzrt ORDER BY mz") == [
        ("broad peak",), ("nan",)
    ]


def test_schema_types(tmp_path):
    """Numbers are DOUBLE, created_date is TIMESTAMP, rt_space is gone, InChIKeys are unique."""
    db_path = _main_db(tmp_path, [])
    types = {
        (table, column): data_type
        for table, column, data_type in _rows(db_path, """
            SELECT table_name, column_name, data_type FROM information_schema.columns""")
    }
    assert not [k for k, t in types.items() if t in ("FLOAT", "FLOAT[]", "REAL")], "float32 columns remain"
    for table in ("compounds", "atlases", "msms_refs", "projects"):
        assert types[(table, "created_date")] == "TIMESTAMP"
    assert types[("msms_refs", "mz")] == "DOUBLE[]"
    assert types[("compound_mzrt", "mz")] == "DOUBLE"
    assert ("compound_mzrt", "rt_space") not in types
    unique = _rows(db_path, """
        SELECT constraint_column_names FROM duckdb_constraints()
        WHERE table_name = 'compounds' AND constraint_type = 'UNIQUE'""")
    assert unique == [(["inchi_key"],)]


def test_compounds_inchi_key_unique_but_many_nulls_allowed(tmp_path):
    import duckdb

    db_path = _main_db(tmp_path, ["c0"])
    with dbi.get_db_connection(db_path) as conn:
        conn.execute("INSERT INTO compounds (compound_uid, label, inchi_key) VALUES ('x1', 'custom 1', NULL)")
        conn.execute("INSERT INTO compounds (compound_uid, label, inchi_key) VALUES ('x2', 'custom 2', NULL)")
    with pytest.raises(duckdb.ConstraintException):
        with dbi.get_db_connection(db_path) as conn:
            conn.execute("INSERT INTO compounds (compound_uid, label, inchi_key) VALUES ('c9', 'dup', 'KEY0')")


def test_custom_compounds_store_null_inchi_key_and_load_as_blank(tmp_path):
    import pandas as pd
    from metatlas2.shared_tools.workflow_objects import Atlas

    db_path = _main_db(tmp_path, ["c0"])
    atlas_df = pd.DataFrame([
        {"label": "custom A", "inchi_key": "", "adduct": "[M+H]+", "rt_peak": 1.0, "mz": 100.0},
        {"label": "custom B", "inchi_key": "", "adduct": "[M+H]+", "rt_peak": 2.0, "mz": 200.0},
    ])
    atlas_df, custom = dbi.prepare_custom_atlas_compounds(atlas_df, db_path)
    atlas = dbi.create_new_atlas_from_dataframe(
        atlas_df, "custom", "QC", "custom", chromatography="HILICZ", polarity="POS",
        main_db_path=db_path, use_input_compound_uids=True,
    )
    dbi.save_atlas_to_database(atlas, db_path, custom_compounds=custom)

    assert _rows(db_path, "SELECT count(*) FROM compounds WHERE inchi_key IS NULL") == [(2,)]
    loaded = Atlas.from_dataframe(dbi.get_atlas_compounds_table(db_path, atlas.atlas_uid))
    assert [c.inchi_key for c in loaded.compound_mzrts.values()] == ["", ""]


def test_atlas_created_date_is_timestamp_but_loads_as_text(tmp_path):
    import datetime

    compounds = _compounds(1)
    atlas = _make_atlas(compounds)
    db_path = _main_db(tmp_path, [c.compound_uid for c in compounds])
    dbi.save_atlas_to_database(atlas, db_path)

    ((stored,),) = _rows(db_path, "SELECT created_date FROM atlases")
    assert isinstance(stored, datetime.datetime)
    df = dbi.get_atlas_compounds_table(db_path, atlas.atlas_uid)
    assert isinstance(df["created_date"].iloc[0], str)


def test_reversed_adduct_spelling_is_saved_canonically(tmp_path):
    compounds = _compounds(2)
    compounds[0].adduct = "[M-H2O+H]+"
    compounds[1].adduct = "[M-H2O-H]-"
    db_path = _main_db(tmp_path, [c.compound_uid for c in compounds])

    dbi.save_atlas_to_database(_make_atlas(compounds), db_path)

    assert _rows(db_path, "SELECT adduct FROM compound_mzrt ORDER BY association_order") == [
        ("[M+H-H2O]+",), ("[M-H-H2O]-",)
    ]
