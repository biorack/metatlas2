from __future__ import annotations

import os
import sys
import getpass
import multiprocessing as mp
import numpy as np
from datetime import datetime

def get_max_workers(max_workers: int | None = None) -> int:
    """Return the number of parallel worker processes to use for extraction.
    """
    default = 2
    if max_workers is None or max_workers <= 0:
        workers = default
    else:
        workers = min(int(max_workers), mp.cpu_count())
    return workers

def _is_jupyter() -> bool:
    """Return True when running inside a Jupyter kernel (notebook or lab)."""
    try:
        from IPython import get_ipython
        shell = get_ipython()
        if shell is None:
            return False
        return shell.__class__.__name__ in ("ZMQInteractiveShell", "TerminalInteractiveShell")
    except ImportError:
        return False


def should_disable_tqdm() -> bool:
    """Return True only when running in a non-interactive batch context.

    tqdm bars are kept enabled when:
      - Running inside a Jupyter notebook/lab (ZMQInteractiveShell), OR
      - stdout is a real TTY (interactive terminal).

    tqdm bars are disabled when:
      - Running as a SLURM batch job AND not in a Jupyter kernel.
    """
    in_jupyter = _is_jupyter()
    if in_jupyter:
        return False
    if "SLURM_JOB_ID" in os.environ:
        return True
    return not sys.stdout.isatty()

def safe_float(value, default: float = float("nan")) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)

def safe_isnan(value) -> bool:
    if value is None:
        return True
    try:
        return bool(np.isnan(float(value)))
    except (TypeError, ValueError):
        return True

def as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, list):
        return value
    try:
        return list(value)
    except TypeError:
        return []

def jsonable_list(value) -> list:
    out = []
    for elem in as_list(value):
        if isinstance(elem, np.generic):
            elem = elem.item()
        out.append(elem)
    return out

def get_provenance() -> dict[str, str]:
    return {
        "analyst": getpass.getuser(),
        "timestamp": datetime.now().isoformat(),
    }
# ---------------------------------------------------------------------------
# Measured RT / m/z: the single definition used at every stage
# (curation creation, GUI curation, transfers, summary outputs)
# ---------------------------------------------------------------------------

def ms1_run_metrics(rts, ints, mzs, rt_min: float | None = None, rt_max: float | None = None
                    ) -> tuple[float, float, float]:
    """Return ``(peak_height, rt_peak, mz_centroid)`` for one run's MS1 points.

    Only points with ``rt_min <= rt <= rt_max`` are used (no bound when ``None``).

    * ``peak_height`` - maximum intensity (NaN intensities count as 0)
    * ``rt_peak``     - RT of the maximum-intensity point
    * ``mz_centroid`` - intensity-weighted mean m/z

    All three are ``nan`` when the run has no point with positive intensity.
    """
    nan = float("nan")
    try:
        rts = np.asarray(rts, dtype=np.float64)
        ints = np.asarray(ints, dtype=np.float64)
        mzs = np.asarray(mzs, dtype=np.float64)
    except (TypeError, ValueError):
        return nan, nan, nan
    if ints.size == 0 or rts.size != ints.size:
        return nan, nan, nan
    ints = np.where(np.isnan(ints), 0.0, ints)
    mask = np.ones(rts.size, dtype=bool)
    if rt_min is not None:
        mask &= rts >= rt_min
    if rt_max is not None:
        mask &= rts <= rt_max
    if not mask.any():
        return nan, nan, nan
    rts, ints = rts[mask], ints[mask]
    mzs = mzs[mask] if mzs.size == mask.size else np.empty(0)
    if ints.max() <= 0:
        return nan, nan, nan

    peak_idx = int(np.argmax(ints))
    peak_height = float(ints[peak_idx])
    rt_peak = float(rts[peak_idx]) if np.isfinite(rts[peak_idx]) else nan
    int_sum = float(np.nansum(ints))
    mz_centroid = float(np.nansum(mzs * ints) / int_sum) if (mzs.size and int_sum > 0) else nan
    return peak_height, rt_peak, mz_centroid


def top3_mean(peak_heights, values) -> float:
    """Mean of *values* over the 3 runs with the highest peak heights.

    Uses all runs when 3 or fewer have a valid peak height.  If the number of valid
    (non-NaN) values differs from the number of valid peak heights, returns the mean
    of all valid values instead.  Returns ``nan`` when there are no valid values.
    """
    ph = np.asarray(peak_heights, dtype=np.float64)
    vals = np.asarray(values, dtype=np.float64)
    valid_vals = ~np.isnan(vals)
    n_valid_vals = int(valid_vals.sum())
    if n_valid_vals == 0:
        return float("nan")
    valid_ph = ~np.isnan(ph)
    if n_valid_vals != int(valid_ph.sum()):
        return float(vals[valid_vals].mean())
    ph_idx = np.flatnonzero(valid_ph)
    top = ph_idx[np.argsort(-ph[ph_idx], kind="stable")][:3]
    return float(np.nanmean(vals[top]))


def measured_rt_mz(rt_arrays, int_arrays, mz_arrays,
                   rt_min: float | None = None, rt_max: float | None = None) -> tuple[float, float]:
    """Return a compound's ``(rt_measured, mz_measured)`` from its per-run MS1 data.

    For each run, :func:`ms1_run_metrics` gives the peak height, the RT of the
    highest-intensity point and the intensity-weighted m/z centroid within
    ``[rt_min, rt_max]``.  ``rt_measured`` and ``mz_measured`` are the
    :func:`top3_mean` of those per-run values (the 3 runs with the highest peak
    heights).  Callers drop excluded runs before calling.
    """
    heights, rt_peaks, mz_centroids = [], [], []
    for rts, ints, mzs in zip(rt_arrays, int_arrays, mz_arrays):
        ph, rt, mz = ms1_run_metrics(rts, ints, mzs, rt_min, rt_max)
        heights.append(ph)
        rt_peaks.append(rt)
        mz_centroids.append(mz)
    return top3_mean(heights, rt_peaks), top3_mean(heights, mz_centroids)
