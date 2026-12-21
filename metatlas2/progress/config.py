"""Settings for progress tracking: where events live and which spreadsheet they go to."""

from __future__ import annotations

import os
from pathlib import Path

#: ID of the "Metabolomics_Tracking" spreadsheet. ``METATLAS2_PROGRESS_SHEET_ID``
#: overrides it (e.g. to trial against a copy).
SPREADSHEET_ID = "1cREKk1Z53ovr1Xa0tkmv_ecnT0vgTJ9HAlo1GQc30bE"

#: A Jira ticket number typed in the sheet links to this URL followed by the number.
JIRA_ISSUE_URL = "https://issues.jgi.doe.gov/browse/USA-"

#: Project-name owners (field 2) that get a row on the Projects tab.
PROJECTS_TAB_OWNERS = ("JGI", "EB", "EGSB")

#: Unix group that owns the shared progress folder.
GROUP = "metatlas"

TAB_PROJECTS = "Projects"
TAB_UNTARGETED = "Untargeted"
TAB_TARGETED = "Targeted"
TAB_CUSTOM = "Custom"
TAB_STANDARDS = "Standards"

_OFF_VALUES = {"off", "0", "false", "no"}


def progress_dir() -> Path | None:
    """Root folder for events and sync state.

    ``METATLAS2_PROGRESS_DIR`` if set, else ``$METATLAS_DATA_DIR/progress``.
    """
    explicit = os.environ.get("METATLAS2_PROGRESS_DIR")
    if explicit:
        return Path(explicit)
    data_dir = os.environ.get("METATLAS_DATA_DIR")
    return Path(data_dir) / "progress" if data_dir else None


def events_dir() -> Path | None:
    root = progress_dir()
    return root / "events" if root is not None else None


def enabled() -> bool:
    """Whether pipeline code should record events.

    Off when ``METATLAS2_PROGRESS`` is ``off``, and in portable mode (off
    NERSC, including the sandbox) unless ``METATLAS2_PROGRESS_DIR`` is set.
    """
    if os.environ.get("METATLAS2_PROGRESS", "").strip().lower() in _OFF_VALUES:
        return False
    if os.environ.get("METATLAS2_PORTABLE") == "true" and not os.environ.get("METATLAS2_PROGRESS_DIR"):
        return False
    return progress_dir() is not None


def spreadsheet_id() -> str:
    """The tracking spreadsheet's ID (env override first)."""
    sheet_id = os.environ.get("METATLAS2_PROGRESS_SHEET_ID") or SPREADSHEET_ID
    if not sheet_id:
        raise ValueError(
            "No tracking spreadsheet configured: set METATLAS2_PROGRESS_SHEET_ID or "
            "metatlas2.progress.config.SPREADSHEET_ID."
        )
    return sheet_id
