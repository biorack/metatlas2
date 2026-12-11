"""Stop PyTables from turning HDF5 contents into arbitrary Python objects.

PyTables (3.11.1 and earlier) unpickles data from an HDF5 file in two places,
both reachable through ``pandas.read_hdf``:

* ``tables.attributeset`` (CVE-2026-134019): any bytes attribute ending in
  ``.`` is passed to ``pickle.loads`` when it is read, which happens while a
  file is opened.
* ``tables.atom.ObjectAtom``: rows of an object-typed VLArray are passed to
  ``pickle.loads``. pandas stores object columns this way in "fixed"-format
  files.

A crafted ``.h5`` can therefore run code as whoever opens it.

Importing this module swaps the ``pickle`` that both modules use for one whose
unpickler refuses every global lookup. Plain values (str, int, float, list,
tuple, dict) still load. Anything that needs a class or function fails: on the
attribute path PyTables returns the attribute as raw bytes; on the ObjectAtom
path it raises ``pickle.UnpicklingError``. Writing is unchanged.

metatlas2's own HDF5 files hold only plain tables with no pickled data, so
reading them is not affected.

Remove this module once a fixed PyTables release is pinned.
"""

from __future__ import annotations

import io
import pickle

import tables.atom as _atom
import tables.attributeset as _attributeset

_GUARDED_MODULES = (_attributeset, _atom)


class _NoGlobalsUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        raise pickle.UnpicklingError(f"refusing to load {module}.{name} from an HDF5 file")


class _SafePickle:
    """Stands in for the ``pickle`` module inside the guarded PyTables modules."""

    UnpicklingError = pickle.UnpicklingError
    HIGHEST_PROTOCOL = pickle.HIGHEST_PROTOCOL
    dumps = staticmethod(pickle.dumps)  # writing is safe; ObjectAtom pickles on write

    @staticmethod
    def loads(data, **kwargs):
        return _NoGlobalsUnpickler(io.BytesIO(data), **kwargs).load()


for _module in _GUARDED_MODULES:
    if not hasattr(_module, "pickle"):
        # PyTables no longer uses a module-level ``pickle`` here, so patching it
        # would silently do nothing. Fail loudly instead and re-check the guard.
        raise ImportError(
            f"pytables_guard: {_module.__name__} has no module-level pickle to replace; "
            "the guard needs updating for this PyTables version"
        )
    _module.pickle = _SafePickle
