"""Run-wide state shared by the pipeline steps."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

import pandas as pd

import metatlas2.progress.events as progress_events
from metatlas2.untargeted.lims import LimsBackend, clean_update_df
from metatlas2.untargeted.status import (
    PolarityTask,
    TaskStatus,
    filter_common_bad_project_names,
    read_task_id_file,
)

if TYPE_CHECKING:  # pragma: no cover
    from metatlas2.untargeted.gnps2 import Gnps2Client

#: LIMS status columns that map to progress steps: column -> (step, polarity).
PROGRESS_STATUS_COLUMNS = {
    "mzmine_neg_status": ("mzmine", "NEG"),
    "mzmine_pos_status": ("mzmine", "POS"),
    "fbmn_neg_status": ("fbmn", "NEG"),
    "fbmn_pos_status": ("fbmn", "POS"),
}
#: LIMS status -> progress status. 01 initiation and 13 waiting record nothing (not started).
_PROGRESS_STATUS = {
    TaskStatus.RUNNING.value: progress_events.IN_PROGRESS,
    TaskStatus.COMPLETE.value: progress_events.DONE,
    TaskStatus.ERROR.value: progress_events.FAILED,
    TaskStatus.NOT_RELEVANT.value: progress_events.NA,
}
#: Steps that cannot happen once a step is '12 not relevant' for a polarity.
_NA_CASCADE = {"mzmine": ("mzmine", "fbmn", "eb", "gnps2_download"), "fbmn": ("fbmn", "eb", "gnps2_download")}


@dataclass
class RunContext:
    """Everything a pipeline step needs: config, LIMS backend, flags.

    Attributes:
        config: Loaded config (see :mod:`metatlas2.untargeted.config`).
        lims: LIMS backend (:class:`LimsClient` or :class:`InMemoryLims`).
        dry_run: Read everything, but do not write LIMS, submit jobs, mirror
            to GNPS2, modify MGF files, or upload to Google Drive.
        direct_input: Optional list of project names; bypasses status filters.
        sbatch_queue_file: When set, MZmine sbatch scripts are appended here for
            the host wrapper to submit (container mode). When unset, ``sbatch``
            is called directly if it is on PATH.
        clock: Returns "now" as epoch seconds (overridable in tests).
    """

    config: dict[str, Any]
    lims: LimsBackend
    dry_run: bool = False
    direct_input: list[str] | None = None
    overwrite_mzmine: bool = False
    overwrite_fbmn: bool = False
    overwrite_zip: bool = False
    overwrite_drive: bool = False
    force_reprocess: bool = False
    sbatch_queue_file: str | None = None
    gnps2: "Gnps2Client | None" = None
    clock: Callable[[], float] = field(default=time.time)
    #: Extra text for the next progress event of (project, step, polarity), e.g. an error reason.
    progress_details: dict[tuple[str, str, str], str] = field(default_factory=dict)
    _status_snapshot: dict[Any, dict[str, Any]] = field(default_factory=dict, repr=False)

    # -- convenience accessors -------------------------------------------------
    @property
    def paths(self) -> dict[str, Any]:
        return self.config["paths"]

    @property
    def output_dir(self) -> str:
        return self.paths["output_dir"]

    @property
    def tasks_table(self) -> str:
        return self.config["lims"]["tasks_table"]

    @property
    def background_designator(self) -> list[str]:
        return self.config["project_selection"]["background_designator"]

    @property
    def group(self) -> str | None:
        return self.paths.get("group")

    def get_gnps2(self) -> "Gnps2Client":
        """Return the GNPS2 client, creating it from config on first use."""
        if self.gnps2 is None:
            from metatlas2.untargeted.gnps2 import Gnps2Client

            self.gnps2 = Gnps2Client.from_config(self.config["gnps2"], dry_run=self.dry_run)
        return self.gnps2

    # -- LIMS helpers ----------------------------------------------------------
    def get_tasks(self) -> pd.DataFrame:
        """Load ``untargeted_tasks``, drop bad names, and apply ``direct_input``."""
        df = self.lims.get_table(self.tasks_table)
        df = filter_common_bad_project_names(df)
        if self.direct_input is not None and not df.empty:
            df = df[df["parent_dir"].isin(self.direct_input)]
        self._status_snapshot = _snapshot_statuses(df)
        return df

    def write_task_updates(self, df: pd.DataFrame, index_list: list, columns: list[str]) -> None:
        """Send the given rows/columns of a tasks dataframe back to LIMS (method=update).

        Status values that changed since :meth:`get_tasks` read them are also
        recorded as progress events (see :mod:`metatlas2.progress`).
        """
        if not index_list:
            return
        cols = ["Key"] + [c for c in columns if c != "Key"]
        updates = df.loc[df.index.isin(sorted(set(index_list))), cols]
        self.lims.update_table(clean_update_df(updates), self.tasks_table, method="update")
        self._record_status_changes(df.loc[df.index.isin(sorted(set(index_list)))], columns)

    # -- progress tracking -------------------------------------------------------
    def progress(self, project: str, step: str, status: str, **kwargs: Any) -> None:
        """Record an untargeted progress event (nothing in dry-run mode)."""
        if self.dry_run:
            return
        progress_events.record("untargeted", project, step, status, **kwargs)

    def note_progress(self, project: str, step: str, polarity: str, detail: str) -> None:
        """Attach *detail* to the next status-change event of (project, step, polarity)."""
        self.progress_details[(project, step, _short_pol(polarity))] = detail

    def _record_status_changes(self, rows: pd.DataFrame, columns: list[str]) -> None:
        for _, row in rows.iterrows():
            before = self._status_snapshot.setdefault(row.get("Key"), {})
            # (step, polarity) -> (status, detail, link, direct?); a direct change beats a '12' cascade.
            pending: dict[tuple[str, str], tuple[str, str, str | None, bool]] = {}
            for col, (step, pol) in PROGRESS_STATUS_COLUMNS.items():
                if col not in columns or col not in row.index:
                    continue
                value = str(row[col])
                if value == before.get(col):
                    continue
                before[col] = value
                status = _PROGRESS_STATUS.get(value)
                if status is None:
                    continue
                for name, event in self._status_events(row, step, pol, status, value).items():
                    if name not in pending or event[3]:
                        pending[name] = event
            for (name, pol), (status, detail, link, _direct) in pending.items():
                self.progress(str(row["parent_dir"]), name, status, polarity=pol, detail=detail, link=link)

    def _status_events(self, row: pd.Series, step: str, pol: str, status: str,
                       lims_value: str) -> dict[tuple[str, str], tuple[str, str, str | None, bool]]:
        """Events for one LIMS status change: the step itself plus, for '12 not relevant', later steps."""
        project = str(row["parent_dir"])
        detail = self.progress_details.pop((project, step, pol), None)
        if step == "mzmine" and status == progress_events.DONE and not detail:
            short = pol.lower()
            counts = [row.get(f"num_{short}_features"), row.get(f"num_{short}_features_in_exctrl"),
                      row.get(f"num_{short}_msms")]
            if all(c is not None and not pd.isna(c) for c in counts):
                detail = (f"{int(counts[0])} features ({int(counts[1])} in extraction controls), "
                          f"{int(counts[2])} MS/MS spectra")
        link = self._gnps2_link(row, pol, "fbmn_task") if step == "fbmn" else None
        events = {(step, pol): (status, detail or f"LIMS {step} status {lims_value}", link, True)}
        if status == progress_events.NA:
            for later in _NA_CASCADE[step][1:]:
                events[(later, pol)] = (status, f"{step} is {lims_value}", None, False)
        return events

    def _gnps2_link(self, row: pd.Series, pol: str, kind: str) -> str | None:
        """GNPS2 status page of the task recorded in the polarity's *kind* task file."""
        try:
            polarity = "negative" if pol == "NEG" else "positive"
            task_id = read_task_id_file(PolarityTask(str(row["output_dir"]), str(row["parent_dir"]),
                                                     polarity).path(kind))
            if not task_id:
                return None
            base = str(self.config.get("gnps2", {}).get("base_url") or "https://gnps2.org").rstrip("/")
            return f"{base}/status?task={task_id}"
        except Exception:
            return None


def _short_pol(polarity: str) -> str:
    return "NEG" if str(polarity).lower().startswith("neg") else "POS"


def _snapshot_statuses(df: pd.DataFrame) -> dict[Any, dict[str, Any]]:
    """``{Key: {status column: value}}`` of the progress-tracked LIMS status columns."""
    if df is None or df.empty or "Key" not in df.columns:
        return {}
    cols = [c for c in PROGRESS_STATUS_COLUMNS if c in df.columns]
    return {key: {c: str(v) for c, v in zip(cols, values)}
            for key, values in zip(df["Key"], df[cols].itertuples(index=False, name=None))}
