"""Write progress state to the "Metabolomics_Tracking" spreadsheet.

Tabs (see :data:`TAB_SPECS`): Projects (overview), Untargeted, Targeted,
Custom and Standards. Every column has an owner:

* ``M``: machine. The sync writes it whenever its value changes.
* ``H``: human. The sync never writes it.
* ``H*``: human, but the sync writes it at specific moments: when the row is
  created, and for a few transitions (``in_user_folder`` na→no when Upload
  turns done; the review columns not-ready→ready-for-review; Type and Rollup
  when a row moves between Targeted and Custom or a newer RTA/TGA appears;
  a ticket number typed in the Projects tab's Jira column becomes a link).

Columns are found by header name, so people may reorder them or add their
own. Rows are matched by key columns. The sync only creates or updates rows
for units touched by new events, so rows people delete stay deleted.

All spreadsheet access goes through a small backend interface
(:class:`SheetBackend`), so the logic can be tested without Google.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Protocol

import re

import metatlas2.progress.config as pcfg
import metatlas2.shared_tools.logging_config as lcf
from metatlas2.progress.events import DONE, FAILED, IN_PROGRESS, NA, NOT_STARTED, STATUSES
from metatlas2.progress.state import (
    POLARITIES,
    UNTARGETED_PROJECT_STEPS,
    ProgressState,
    TargetedRow,
    parse_project_name,
    run_key,
)

logger = lcf.get_logger("progress.sheet")

STATUS = "status"
TEXT = "text"
NUMBER = "number"
LINK = "link"
FORMULA = "formula"
CHECKBOX = "checkbox"
CHOICE = "choice"
DATE = "date"

REVIEW_CHOICES = ("not-ready", "ready-for-review", "reviewed", "changes-requested")
IN_USER_FOLDER_CHOICES = ("yes", "no", "na")
RESULTS_SENT_CHOICES = ("yes", "no", "na")
PRIORITY_CHOICES = ("high", "medium", "low", "na")
TYPE_CHOICES = ("standard", "custom")
NOT_READY, READY_FOR_REVIEW = REVIEW_CHOICES[0], REVIEW_CHOICES[1]

#: (background, text) colours for status and choice values.
VALUE_COLORS = {
    DONE: ("#d4edbc", "#11734b"),
    IN_PROGRESS: ("#bfe1f6", "#0a53a8"),
    FAILED: ("#ffcfc9", "#b10202"),
    NOT_STARTED: ("#e6e6e6", "#3d3d3d"),
    NA: ("#f3f3f3", "#999999"),
    "yes": ("#d4edbc", "#11734b"),
    "no": ("#e6e6e6", "#3d3d3d"),
    "reviewed": ("#d4edbc", "#11734b"),
    "ready-for-review": ("#e6cff2", "#5a3286"),
    "changes-requested": ("#ffcfc9", "#b10202"),
    "not-ready": ("#e6e6e6", "#3d3d3d"),
    "high": ("#ffcfc9", "#b10202"),
    "medium": ("#ffe5a0", "#473821"),
    "custom": ("#e6cff2", "#5a3286"),
    "standard": ("#e6e6e6", "#3d3d3d"),
}


@dataclass(frozen=True)
class Column:
    name: str
    owner: str = "M"
    kind: str = TEXT
    choices: tuple[str, ...] = ()
    width: int = 110


@dataclass(frozen=True)
class TabSpec:
    name: str
    key: tuple[str, ...]
    columns: tuple[Column, ...]

    def column(self, name: str) -> Column:
        """The column spec for *name*; a human-added column counts as ``H`` text."""
        for col in self.columns:
            if col.name == name:
                return col
        return Column(name, "H")

    @property
    def required(self) -> list[str]:
        """Headers the sync cannot work without (keys, M and H* columns)."""
        names = list(self.key)
        names += [c.name for c in self.columns if c.owner in ("M", "H*") and c.name not in names]
        return names


def _status_col(name: str) -> Column:
    return Column(name, "M", STATUS, STATUSES, 105)


#: Projects columns written by the sync at specific moments (see :meth:`_Sync.update_projects`).
PROJECT_REVIEW = "Targ/Untarg Review"
RESULTS_SENT = "Results sent to user"

PROJECTS_SPEC = TabSpec(pcfg.TAB_PROJECTS, ("Project",), (
    Column("Jira", "H*", width=45),
    Column("Priority", "H*", CHOICE, PRIORITY_CHOICES, 75),
    Column("Project", width=538),
    Column("Owner", width=65),
    Column("Acquired", width=90),
    Column("Proposal", width=85),
    Column("PI", "H*", width=37),
    Column("Chrom", width=85),
    _status_col("Untargeted"),
    Column("Untargeted detail", width=150),
    _status_col("Targeted"),
    Column("Targeted detail", width=260),
    Column(PROJECT_REVIEW, "H*", CHOICE, REVIEW_CHOICES, 135),
    _status_col("Custom Analysis"),
    Column("Custom detail", width=260),
    Column(RESULTS_SENT, "H*", CHOICE, RESULTS_SENT_CHOICES, 105),
    Column("Notes", "H", width=260),
    Column("Pending tasks", "H", width=260),
    Column("Updated", width=130),
))

UNTARGETED_SPEC = TabSpec(pcfg.TAB_UNTARGETED, ("Project", "Polarity"), (
    Column("Jira", "H*", FORMULA, width=45),
    Column("Project", width=430),
    Column("Owner", width=65),
    Column("Polarity", width=70),
    _status_col("MZmine"),
    _status_col("FBMN"),
    _status_col("EB"),
    _status_col("GNPS2 download"),
    _status_col("Upload"),
    Column("in_user_folder", "H*", CHOICE, IN_USER_FOLDER_CHOICES, 105),
    Column("FBMN link", kind=LINK, width=90),
    Column("EB link", kind=LINK, width=90),
    Column("Gdrive link", kind=LINK, width=90),
    Column("Updated", width=130),
))


def _targeted_spec(name: str) -> TabSpec:
    return TabSpec(name, ("Project", "RTA", "TGA", "Polarity", "Atlas"), (
        Column("Jira", "H*", FORMULA, width=45),
        Column("Project", width=430),
        Column("Chrom", width=85),
        Column("RTA", kind=NUMBER, width=50),
        Column("TGA", kind=NUMBER, width=50),
        Column("Polarity", width=70),
        Column("Atlas", width=110),
        Column("Type", "H*", CHOICE, TYPE_CHOICES, 95),
        Column("Rollup", "H*", CHECKBOX, width=65),
        _status_col("Setup"),
        _status_col("RT align"),
        _status_col("Auto-ID"),
        _status_col("Curation"),
        _status_col("Summary"),
        _status_col("Upload"),
        Column("Results link", kind=LINK, width=90),
        Column("Release note", width=300),
        Column("Analyst", width=90),
        Column("Updated", width=130),
    ))


TARGETED_SPEC = _targeted_spec(pcfg.TAB_TARGETED)
CUSTOM_SPEC = _targeted_spec(pcfg.TAB_CUSTOM)

STANDARDS_SPEC = TabSpec(pcfg.TAB_STANDARDS, ("Run name",), (
    Column("Jira", "H*", FORMULA, width=45),
    Column("Run name", width=320),
    Column("Project", width=430),
    Column("Analyst", width=90),
    _status_col("Setup"),
    _status_col("Annotation"),
    Column("Annotation Review", "H*", CHOICE, REVIEW_CHOICES, 135),
    _status_col("RT align"),
    Column("Deposit Review", "M", STATUS, STATUSES, 116),
    _status_col("Deposit"),
    Column("Annotation version", width=119),
    Column("Results link", kind=LINK, width=90),
    Column("Updated", width=130),
    Column("Reviewer Notes", "H", width=260),
    Column("Other Notes", "H", width=260),
))

TAB_SPECS = (PROJECTS_SPEC, UNTARGETED_SPEC, TARGETED_SPEC, CUSTOM_SPEC, STANDARDS_SPEC)
SPEC_BY_NAME = {spec.name: spec for spec in TAB_SPECS}

#: Status columns of the Targeted/Custom tabs, in workflow order, with their step.
TARGETED_STEP_COLUMNS = (
    ("Setup", "setup"), ("RT align", "rt_alignment"), ("Auto-ID", "auto_id"),
    ("Curation", "curation"), ("Summary", "summary"), ("Upload", "upload"),
)
STANDARDS_STEP_COLUMNS = (
    ("Setup", "setup"), ("Annotation", "annotation"), ("RT align", "rt_alignment"),
    ("Deposit Review", "deposit_preview"), ("Deposit", "deposit"),
)
#: Status columns of the Untargeted tab, and the per-polarity step they show.
UNTARGETED_POLARITY_COLUMNS = (
    ("MZmine", "mzmine"), ("FBMN", "fbmn"), ("EB", "eb"), ("GNPS2 download", "gnps2_download"),
)
UNTARGETED_STATUS_COLUMNS = tuple(c for c, _ in UNTARGETED_POLARITY_COLUMNS) + ("Upload",)
#: Untargeted steps counted by the Projects tab's "Untargeted detail" ("NEG: 2/3").
UNTARGETED_DETAIL_COLUMNS = ("MZmine", "FBMN", "EB")
#: Text columns that are clipped instead of wrapped, so rows stay one line high.
CLIPPED_COLUMNS = ("Release note", "Untargeted detail", "Targeted detail", "Custom detail", "Notes",
                   "Pending tasks", "Reviewer Notes", "Other Notes")


# ---------------------------------------------------------------------------
# Value helpers
# ---------------------------------------------------------------------------
def norm(value: Any) -> str:
    """Comparable string form of a cell value (as read with FORMULA rendering)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value)
    if text.upper() in ("TRUE", "FALSE"):
        return text.upper()
    return text


def is_ticked(value: Any) -> bool:
    return norm(value) == "TRUE"


def rollup(statuses: Iterable[str]) -> str:
    """Combine statuses: failed > done (all done/na) > in-progress > not-started; na if empty or all na."""
    values = [s for s in statuses if s]
    if not values:
        return NA
    if FAILED in values:
        return FAILED
    if all(s in (DONE, NA) for s in values):
        return DONE if DONE in values else NA
    if any(s in (IN_PROGRESS, DONE) for s in values):
        return IN_PROGRESS
    return NOT_STARTED


def local_time(ts: str) -> str:
    """``2026-12-18T21:32:05.123456Z`` -> local ``2026-12-18 13:32``."""
    if not ts:
        return ""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ts


def hyperlink(url: str | None, label: str = "open") -> str:
    if not url:
        return ""
    return f'=HYPERLINK("{url.replace(chr(34), chr(34) * 2)}","{label}")'


_JIRA_NUMBER = re.compile(r"^\s*(?:USA)?[\s-]*(\d+)\s*$", re.IGNORECASE)


def jira_link(value: Any) -> str | None:
    """A typed ticket number (``374`` or ``USA-374``) as a link to the issue; None for anything else."""
    if isinstance(value, bool):
        return None
    match = _JIRA_NUMBER.match(norm(value))
    return f'=HYPERLINK("{pcfg.JIRA_ISSUE_URL}{match[1]}","{match[1]}")' if match else None


def is_jira_formula(value: Any) -> bool:
    """Whether a Jira cell holds the lookup formula the sync wrote (not a value typed over it)."""
    return isinstance(value, str) and value.startswith("=") and "XLOOKUP(" in value.upper()


def col_letter(index: int) -> str:
    """0-based column index -> A1 letters."""
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _int(value: Any) -> int | None:
    try:
        return int(float(norm(value)))
    except ValueError:
        return None


def _status(rec: dict[str, Any] | None) -> str:
    return rec["status"] if rec else NOT_STARTED


def _note(rec: dict[str, Any] | None, label: str = "") -> str:
    if not rec:
        return ""
    head = " · ".join(x for x in (label, rec["status"], local_time(rec.get("ts", "")), rec.get("user", "")) if x)
    lines = [head]
    if rec.get("detail"):
        lines.append(str(rec["detail"]))
    if rec.get("link"):
        lines.append(str(rec["link"]))
    return "\n".join(lines)


def _latest(recs: Iterable[dict[str, Any] | None]) -> dict[str, Any] | None:
    recs = [r for r in recs if r]
    return max(recs, key=lambda r: (r.get("ts", ""), r.get("file", ""))) if recs else None


# ---------------------------------------------------------------------------
# Desired rows, rendered from state
# ---------------------------------------------------------------------------
@dataclass
class Desired:
    """What the sync wants a row to show."""

    tab: str
    key: tuple[str, ...]
    values: dict[str, Any]
    notes: dict[str, str] = field(default_factory=dict)


def untargeted_desired(project: str, entry: dict[str, Any]) -> list[Desired]:
    """One row per polarity. Upload (one zip per project) is shown on both rows."""
    steps = entry["steps"]
    upload = steps.get("upload")
    project_recs = [steps.get(step) for step in UNTARGETED_PROJECT_STEPS]
    out = []
    for pol in POLARITIES:
        values: dict[str, Any] = {"Project": project, "Owner": parse_project_name(project)["owner"],
                                  "Polarity": pol}
        notes: dict[str, str] = {}
        recs = []
        for col, step in UNTARGETED_POLARITY_COLUMNS:
            rec = steps.get(f"{step}:{pol}")
            recs.append(rec)
            values[col] = _status(rec)
            notes[col] = _note(rec)
            if col in ("FBMN", "EB"):
                values[f"{col} link"] = hyperlink((rec or {}).get("link"))
        values["Upload"] = _status(upload)
        notes["Upload"] = _note(upload)
        values["Gdrive link"] = hyperlink((upload or {}).get("link"))
        values["Updated"] = local_time((_latest(recs + project_recs) or {}).get("ts", ""))
        out.append(Desired(pcfg.TAB_UNTARGETED, (project, pol), values, notes))
    return out


def targeted_desired(row: TargetedRow) -> Desired:
    tab = pcfg.TAB_CUSTOM if row.type == "custom" else pcfg.TAB_TARGETED
    values: dict[str, Any] = {
        "Project": row.project,
        "Chrom": row.chromatography or parse_project_name(row.project)["chromatography"],
        "RTA": row.rta,
        "TGA": row.tga,
        "Polarity": row.polarity,
        "Atlas": row.atlas,
    }
    notes: dict[str, str] = {}
    for col, step in TARGETED_STEP_COLUMNS:
        rec = row.steps.get(step)
        values[col] = _status(rec)
        notes[col] = _note(rec)
    upload, summary = row.steps.get("upload"), row.steps.get("summary")
    values["Results link"] = hyperlink((upload or {}).get("link") or (summary or {}).get("link"))
    values["Release note"] = ((upload or {}).get("detail") or "") if _status(upload) == DONE else ""
    analyst_rec = row.steps.get("curation") or row.steps.get("setup")
    values["Analyst"] = (analyst_rec or {}).get("user", "")
    values["Updated"] = local_time((_latest(row.steps.values()) or {}).get("ts", ""))
    key = (row.project, str(row.rta), str(row.tga), row.polarity, row.atlas)
    return Desired(tab, key, values, notes)


def annotation_version(entry: dict[str, Any]) -> str:
    """``N-M``: annotation run N and alignment run M of the run's latest step ("N" before any alignment)."""
    rec = _latest(r for r in entry["steps"].values() if r.get("annotation_run_id") is not None)
    ids = rec if rec is not None else entry["meta"]
    annotation, alignment = ids.get("annotation_run_id"), ids.get("alignment_run_id")
    if annotation is None:
        return ""
    return f"{annotation}-{alignment}" if alignment is not None else str(annotation)


def standards_desired(name: str, entry: dict[str, Any]) -> Desired:
    steps = entry["steps"]
    values: dict[str, Any] = {"Run name": name, "Analyst": entry["meta"].get("analyst", "")}
    if entry["meta"].get("project"):
        values["Project"] = entry["meta"]["project"]
    notes: dict[str, str] = {}
    for col, step in STANDARDS_STEP_COLUMNS:
        rec = steps.get(step)
        values[col] = _status(rec)
        notes[col] = _note(rec)
    values["Annotation version"] = annotation_version(entry)
    linked = _latest(r for r in steps.values() if r.get("link"))
    values["Results link"] = hyperlink((linked or {}).get("link"))
    values["Updated"] = local_time((_latest(steps.values()) or {}).get("ts", ""))
    return Desired(pcfg.TAB_STANDARDS, (name,), values, notes)


# ---------------------------------------------------------------------------
# Spreadsheet access
# ---------------------------------------------------------------------------
class SheetBackend(Protocol):
    """Row and column indices are 0-based; row 0 is the header."""

    def read(self, tab: str) -> list[list[Any]]: ...

    def insert_rows(self, tab: str, index: int, count: int) -> None: ...

    def delete_rows(self, tab: str, indices: list[int]) -> None: ...

    def write(self, tab: str, cells: list[tuple[int, int, Any]]) -> None: ...

    def set_notes(self, tab: str, notes: list[tuple[int, int, str]]) -> None: ...


@dataclass(frozen=True)
class RowFormula:
    """A formula that refers to its own row; ``{row}`` is filled in when written."""

    template: str

    def __str__(self) -> str:
        return self.template


class Table:
    """In-memory copy of one tab that mirrors the changes the sync makes.

    Structural changes (insert/delete) go to the backend immediately. Cell
    values and notes are buffered against row objects (not indices) and sent
    in one call each by :meth:`flush`, so row positions are resolved after
    every insert and delete of the sync.
    """

    def __init__(self, spec: TabSpec, backend: SheetBackend) -> None:
        self.spec = spec
        self.backend = backend
        values = backend.read(spec.name)
        if not values:
            raise ValueError(f"Tab {spec.name!r} is empty; run 'metatlas2.sh progress setup-sheet' first.")
        self.header = [str(h).strip() for h in values[0]]
        missing = [name for name in spec.required if name not in self.header]
        if missing:
            raise ValueError(f"Tab {spec.name!r} is missing required columns: {missing}")
        self.col = {name: i for i, name in enumerate(self.header) if name}
        width = len(self.header)
        self.rows: list[list[Any]] = [list(r)[:width] + [""] * (width - len(r)) for r in values[1:]]
        self._key_cols = {self.col[k] for k in spec.key}
        self._index: dict[tuple[str, ...], list[Any]] | None = None
        self._cells: dict[int, dict[int, Any]] = {}
        self._notes: dict[int, dict[int, str]] = {}

    # -- reading -------------------------------------------------------------
    def get(self, row: list[Any], name: str) -> Any:
        idx = self.col.get(name)
        return row[idx] if idx is not None else ""

    def text(self, row: list[Any], name: str) -> str:
        return norm(self.get(row, name)).strip()

    def key_of(self, row: list[Any]) -> tuple[str, ...]:
        return tuple(self.text(row, k) for k in self.spec.key)

    def find(self, key: tuple[str, ...]) -> list[Any] | None:
        if self._index is None:
            self._index = {}
            for row in self.rows:
                self._index.setdefault(self.key_of(row), row)
        return self._index.get(tuple(norm(k).strip() for k in key))

    def data_rows(self) -> list[list[Any]]:
        """Rows with a non-empty first key column."""
        return [r for r in self.rows if self.text(r, self.spec.key[0])]

    # -- writing ---------------------------------------------------------------
    def set(self, row: list[Any], name: str, value: Any) -> bool:
        """Set a cell if its value differs. Returns whether it changed."""
        idx = self.col.get(name)
        if idx is None:
            return False
        stored = _stored(value)
        if norm(row[idx]) == norm(stored):
            return False
        row[idx] = stored
        if idx in self._key_cols:
            self._index = None
        self._cells.setdefault(id(row), {})[idx] = value
        return True

    def note(self, row: list[Any], name: str, text: str) -> None:
        idx = self.col.get(name)
        if idx is not None:
            self._notes.setdefault(id(row), {})[idx] = text

    def insert_top(self, count: int) -> list[list[Any]]:
        """Insert *count* empty rows right below the header and return them."""
        if count <= 0:
            return []
        self.backend.insert_rows(self.spec.name, 1, count)
        new = [[""] * len(self.header) for _ in range(count)]
        self.rows[0:0] = new
        self._index = None
        return new

    def delete(self, rows: list[list[Any]]) -> None:
        ids = {id(r) for r in rows}
        indices = [i + 1 for i, r in enumerate(self.rows) if id(r) in ids]
        if not indices:
            return
        self.backend.delete_rows(self.spec.name, sorted(indices, reverse=True))
        self.rows = [r for r in self.rows if id(r) not in ids]
        self._index = None
        for rid in ids:
            self._cells.pop(rid, None)
            self._notes.pop(rid, None)

    def flush(self) -> int:
        """Send buffered values and notes. Returns the number of cells written."""
        position = {id(r): i + 1 for i, r in enumerate(self.rows)}
        cells = []
        for rid, cols in self._cells.items():
            if rid not in position:
                continue
            for c, v in cols.items():
                if isinstance(v, RowFormula):
                    v = v.template.format(row=position[rid] + 1)
                cells.append((position[rid], c, v))
        notes = [(position[rid], c, t) for rid, cols in self._notes.items() if rid in position
                 for c, t in cols.items()]
        if cells:
            self.backend.write(self.spec.name, sorted(cells, key=lambda x: (x[0], x[1])))
        if notes:
            self.backend.set_notes(self.spec.name, sorted(notes))
        self._cells.clear()
        self._notes.clear()
        return len(cells)


def _stored(value: Any) -> Any:
    """Value as Sheets stores it: a leading apostrophe only forces text."""
    if isinstance(value, str) and value.startswith("'"):
        return value[1:]
    if isinstance(value, RowFormula):
        return value.template
    return value


def _cell_value(col: Column, value: Any) -> Any:
    """Value to send with USER_ENTERED input: plain text is forced to stay text."""
    if col.kind == TEXT and isinstance(value, str) and value and not value.startswith("="):
        return "'" + value
    return value


def _copy_value(value: Any) -> Any:
    """A value read (FORMULA rendering) from one tab, to write into another unchanged."""
    if isinstance(value, str) and value and not value.startswith("="):
        return "'" + value
    return value


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------
@dataclass
class SyncReport:
    created: dict[str, int] = field(default_factory=dict)
    updated_cells: dict[str, int] = field(default_factory=dict)
    moved: list[str] = field(default_factory=list)
    deleted_placeholders: int = 0
    reclassified: list[str] = field(default_factory=list)

    def summary(self) -> str:
        parts = [f"{tab}: +{n} row(s)" for tab, n in self.created.items() if n]
        parts += [f"{tab}: {n} cell(s)" for tab, n in self.updated_cells.items() if n]
        if self.moved:
            parts.append(f"moved {len(self.moved)} row(s) between Targeted and Custom")
        if self.deleted_placeholders:
            parts.append(f"removed {self.deleted_placeholders} placeholder row(s)")
        return "; ".join(parts) or "no changes"


#: Called as ``(project, scope)`` when a row's Type was changed in the sheet.
#: Persists a ``reclassify`` event and returns ``(event, file_name)``, or None.
ReclassifyRecorder = Callable[[str, dict[str, Any]], "tuple[dict[str, Any], str] | None"]


class _Sync:
    def __init__(self, backend: SheetBackend, state: ProgressState, touched: set[tuple[str, str]],
                 record_reclassify: ReclassifyRecorder | None) -> None:
        self.backend = backend
        self.state = state
        self.touched = set(touched)
        self.record_reclassify = record_reclassify
        self.report = SyncReport()
        self.tables: dict[str, Table] = {}

    def table(self, spec: TabSpec) -> Table:
        if spec.name not in self.tables:
            self.tables[spec.name] = Table(spec, self.backend)
        return self.tables[spec.name]

    def jira_formula(self, table: Table) -> RowFormula:
        """The row's project looked up in the Projects tab's Jira column, as a link to the issue."""
        return jira_formula(self.table(PROJECTS_SPEC).col, table.col)

    # -- which targeted rows were touched ------------------------------------------
    def touched_runs(self) -> dict[str, set[str] | None]:
        """Touched targeted runs -> the analysis keys touched (None: all of the run's rows)."""
        out: dict[str, set[str] | None] = {key: None for kind, key in self.touched if kind == "run"}
        for kind, key in self.touched:
            if kind == "analysis":
                rkey = key.rsplit("|", 2)[0]
                keys = out.setdefault(rkey, set())
                if keys is not None:
                    keys.add(key)
        return out

    def touched_targeted_rows(self) -> list[TargetedRow]:
        rows = []
        for rkey, keys in sorted(self.touched_runs().items()):
            rows += [r for r in self.state.targeted_rows(rkey) if keys is None or r.key in keys]
        return rows

    # -- phase 1: Targeted <-> Custom moves -------------------------------------
    def move_rows(self) -> None:
        targeted, custom = self.table(TARGETED_SPEC), self.table(CUSTOM_SPEC)
        moves: list[tuple[Table, Table, list[Any], str]] = []
        # Sheet-driven: someone changed a row's Type.
        for src, dst, wanted in ((targeted, custom, "custom"), (custom, targeted, "standard")):
            for row in src.data_rows():
                if src.text(row, "Type").lower() == wanted:
                    moves.append((src, dst, row, wanted))
                    self.reclassify_from_sheet(src, row, wanted)
        # State-driven ('progress set-type' or the run's custom flag): a touched row on the wrong tab.
        for trow in self.touched_targeted_rows():
            want, other = (custom, targeted) if trow.type == "custom" else (targeted, custom)
            row = other.find((trow.project, str(trow.rta), str(trow.tga), trow.polarity, trow.atlas))
            if row is not None and not any(r is row for _, _, r, _ in moves):
                moves.append((other, want, row, trow.type))
        for src, dst, row, new_type in moves:
            self.move(src, dst, row, new_type)

    def reclassify_from_sheet(self, table: Table, row: list[Any], new_type: str) -> None:
        project, rta, tga, polarity, atlas = table.key_of(row)
        if _int(rta) is None or _int(tga) is None:
            return
        scope = {"rta": _int(rta), "tga": _int(tga), "polarity": polarity or None,
                 "atlas": atlas or None, "type": new_type}
        result = self.record_reclassify(project, scope) if self.record_reclassify is not None else None
        if result is None:
            stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
            event = {"workflow": "targeted", "unit": project, "step": "reclassify", "status": DONE,
                     "ts": stamp, "user": "sheet", "source": "sheet",
                     "scope": {k: v for k, v in scope.items() if v is not None},
                     "detail": None, "link": None}
            result = (event, f"sheet-{stamp}")
        self.touched |= self.state.apply(*result)
        label = " ".join(x for x in (project, f"RTA{rta}/TGA{tga}", polarity, atlas) if x)
        self.report.reclassified.append(f"{label} -> {new_type}")

    def move(self, src: Table, dst: Table, row: list[Any], new_type: str) -> None:
        key = src.key_of(row)
        values = {name: src.get(row, name) for name in src.header if name}
        src.delete([row])
        new_row = dst.insert_top(1)[0]
        for name, value in values.items():
            if name not in dst.col or name in ("Type", "Rollup", "Jira"):
                continue
            col = dst.spec.column(name)
            dst.set(new_row, name, _cell_value(col, value) if col.owner == "M" else _copy_value(value))
        jira = values.get("Jira", "")
        if is_jira_formula(jira):
            dst.set(new_row, "Jira", self.jira_formula(dst))
        else:
            dst.set(new_row, "Jira", _copy_value(jira))
        dst.set(new_row, "Type", new_type)
        self.tick(dst, new_row)
        self.ensure_one_tick(src, (key[0], key[3], key[4]))
        self.report.moved.append(" ".join(k for k in key if k))

    # -- Rollup ticks ------------------------------------------------------------
    @staticmethod
    def analysis_of(table: Table, row: list[Any]) -> tuple[str, str, str]:
        key = table.key_of(row)
        return (key[0], key[3], key[4])

    def recency(self, table: Table, row: list[Any]) -> tuple[str, int, int]:
        project, rta, tga = table.key_of(row)[:3]
        r, t = _int(rta), _int(tga)
        if r is None or t is None:
            return ("", -1, -1)
        run = self.state.data["targeted_runs"].get(run_key(project, r, t)) or {}
        return (run.get("setup_ts", ""), r, t)

    def rows_of_analysis(self, table: Table, analysis: tuple[str, str, str]) -> list[list[Any]]:
        return [r for r in table.data_rows() if self.analysis_of(table, r) == analysis]

    def tick(self, table: Table, row: list[Any]) -> None:
        """Tick *row* and untick the other rows of the same analysis in *table*."""
        for other in self.rows_of_analysis(table, self.analysis_of(table, row)):
            if other is not row:
                table.set(other, "Rollup", False)
        table.set(row, "Rollup", True)

    def ensure_one_tick(self, table: Table, analysis: tuple[str, str, str]) -> None:
        """If no row of *analysis* is ticked in *table*, tick the newest one."""
        rows = self.rows_of_analysis(table, analysis)
        if rows and not any(is_ticked(table.get(r, "Rollup")) for r in rows):
            table.set(max(rows, key=lambda r: self.recency(table, r)), "Rollup", True)

    def tick_new_rows(self, table: Table, new_rows: list[list[Any]]) -> None:
        """A new row takes the Rollup tick only if it is the newest run of its analysis."""
        new_ids = {id(r) for r in new_rows}
        for row in new_rows:
            table.set(row, "Rollup", False)
        for analysis in {self.analysis_of(table, r) for r in new_rows}:
            rows = self.rows_of_analysis(table, analysis)
            newest = max(rows, key=lambda r: (self.recency(table, r), id(r) in new_ids))
            if id(newest) in new_ids:
                self.tick(table, newest)

    # -- phase 2: detail tabs ------------------------------------------------------
    def desired_rows(self) -> list[Desired]:
        out: list[Desired] = []
        for kind, key in sorted(self.touched):
            if kind == "untargeted":
                entry = self.state.untargeted(key)
                if entry:
                    out += untargeted_desired(key, entry)
            elif kind == "standards":
                entry = self.state.standards(key)
                if entry:
                    out.append(standards_desired(key, entry))
        out += [targeted_desired(row) for row in self.touched_targeted_rows()]
        return out

    def remove_placeholders(self) -> None:
        """Drop a run's placeholder row (setup failed early) once its analyses are known."""
        for rkey in self.touched_runs():
            if not any(r.polarity for r in self.state.targeted_rows(rkey)):
                continue
            project, rta, tga = rkey.rsplit("|", 2)
            for spec in (TARGETED_SPEC, CUSTOM_SPEC):
                table = self.table(spec)
                placeholder = table.find((project, rta, tga, "", ""))
                if placeholder is not None:
                    table.delete([placeholder])
                    self.ensure_one_tick(table, (project, "", ""))
                    self.report.deleted_placeholders += 1

    def upsert(self, desired: list[Desired]) -> None:
        by_tab: dict[str, list[Desired]] = {}
        for d in desired:
            by_tab.setdefault(d.tab, []).append(d)
        for tab_name, items in by_tab.items():
            table = self.table(SPEC_BY_NAME[tab_name])
            new_items = [d for d in items if table.find(d.key) is None]
            created = dict(zip((id(d) for d in new_items), table.insert_top(len(new_items))))
            self.report.created[tab_name] = self.report.created.get(tab_name, 0) + len(created)
            for d in items:
                is_new = id(d) in created
                row = created[id(d)] if is_new else table.find(d.key)
                before = {name: table.text(row, name) for name in d.values}
                for name, value in d.values.items():
                    col = table.spec.column(name)
                    if col.owner == "M":
                        table.set(row, name, _cell_value(col, value))
                for name, text in d.notes.items():
                    if text:
                        table.note(row, name, text)
                self.human_star(table, row, d, is_new, before)
            if tab_name in (pcfg.TAB_TARGETED, pcfg.TAB_CUSTOM) and created:
                self.tick_new_rows(table, list(created.values()))

    def human_star(self, table: Table, row: list[Any], d: Desired, is_new: bool,
                   before: dict[str, str]) -> None:
        """H* columns: set on new rows, and on the defined transitions."""
        tab = table.spec.name
        if is_new and table.spec.column("Jira").kind == FORMULA:
            table.set(row, "Jira", self.jira_formula(table))
        if is_new and tab in (pcfg.TAB_TARGETED, pcfg.TAB_CUSTOM):
            table.set(row, "Type", "custom" if tab == pcfg.TAB_CUSTOM else "standard")
        if tab == pcfg.TAB_UNTARGETED:
            upload_done = d.values.get("Upload") == DONE
            if is_new:
                table.set(row, "in_user_folder", "no" if upload_done else "na")
            elif upload_done and before.get("Upload") != DONE \
                    and table.text(row, "in_user_folder").lower() in ("", "na"):
                table.set(row, "in_user_folder", "no")
        if tab == pcfg.TAB_STANDARDS:
            annotated = d.values.get("Annotation") == DONE
            if is_new:
                table.set(row, "Annotation Review", READY_FOR_REVIEW if annotated else NOT_READY)
            elif annotated and before.get("Annotation") != DONE \
                    and table.text(row, "Annotation Review").lower() in ("", NOT_READY):
                table.set(row, "Annotation Review", READY_FOR_REVIEW)

    # -- phase 3: Projects -----------------------------------------------------------
    def update_projects(self) -> None:
        projects = self.table(PROJECTS_SPEC)
        owners = {o.upper() for o in pcfg.PROJECTS_TAB_OWNERS}
        wanted = sorted({key for kind, key in self.touched if kind == "project" and key})
        new_names = [p for p in wanted if projects.find((p,)) is None and self.state.project_has_origin(p)
                     and parse_project_name(p)["owner"] in owners]
        new_rows = projects.insert_top(len(new_names))
        self.report.created[projects.spec.name] = len(new_rows)
        for name, row in zip(new_names, new_rows):
            meta = parse_project_name(name)
            for col, value in (("Project", name), ("Owner", meta["owner"]), ("Acquired", meta["acquired"]),
                               ("Proposal", meta["proposal"]), ("PI", meta["pi"]),
                               ("Chrom", meta["chromatography"])):
                projects.set(row, col, _cell_value(projects.spec.column(col), value))
            projects.set(row, "Priority", NA)
            projects.set(row, PROJECT_REVIEW, NOT_READY)
            projects.set(row, RESULTS_SENT, "no")
        new_ids = {id(r) for r in new_rows}

        untargeted = self.table(UNTARGETED_SPEC)
        targeted, custom = self.table(TARGETED_SPEC), self.table(CUSTOM_SPEC)
        u_rows: dict[str, list[list[Any]]] = {}
        for r in untargeted.data_rows():
            u_rows.setdefault(untargeted.text(r, "Project"), []).append(r)
        t_rows, c_rows = self.ticked_rows_by_project(targeted), self.ticked_rows_by_project(custom)
        for row in projects.data_rows():
            name = projects.text(row, "Project")
            link = jira_link(projects.get(row, "Jira"))
            if link:
                projects.set(row, "Jira", link)
            before = {c: projects.text(row, c) for c in ("Untargeted", "Targeted")}
            rows = u_rows.get(name, [])
            u = rollup(untargeted.text(r, c) for r in rows for c in UNTARGETED_STATUS_COLUMNS) if rows \
                else NOT_STARTED
            t, t_detail = self.targeted_rollup(targeted, t_rows.get(name, []), NOT_STARTED)
            c, c_detail = self.targeted_rollup(custom, c_rows.get(name, []), NA)
            for col, value in (("Untargeted", u), ("Untargeted detail", self.untargeted_detail(untargeted, rows)),
                               ("Targeted", t), ("Targeted detail", t_detail),
                               ("Custom Analysis", c), ("Custom detail", c_detail)):
                projects.set(row, col, _cell_value(projects.spec.column(col), value))
            latest = self.state.latest_ts(name)
            if latest:
                projects.set(row, "Updated", _cell_value(projects.spec.column("Updated"), local_time(latest)))
            was_ready = id(row) not in new_ids and _ready(before["Untargeted"], before["Targeted"])
            if _ready(u, t) and not was_ready and projects.text(row, PROJECT_REVIEW).lower() in ("", NOT_READY):
                projects.set(row, PROJECT_REVIEW, READY_FOR_REVIEW)

    @staticmethod
    def untargeted_detail(table: Table, rows: list[list[Any]]) -> str:
        """Per polarity, MZmine/FBMN/EB done out of those that apply: "NEG: 1/3 · POS: error"."""
        parts = []
        for pol in POLARITIES:
            row = next((r for r in rows if table.text(r, "Polarity") == pol), None)
            if row is None:
                continue
            statuses = [table.text(row, c) for c in UNTARGETED_DETAIL_COLUMNS]
            applicable = [s for s in statuses if s != NA]
            if FAILED in statuses:
                text = "error"
            elif not applicable:
                text = NA
            else:
                text = f"{applicable.count(DONE)}/{len(applicable)}"
            parts.append(f"{pol}: {text}")
        return " · ".join(parts)

    @staticmethod
    def ticked_rows_by_project(table: Table) -> dict[str, list[list[Any]]]:
        out: dict[str, list[list[Any]]] = {}
        for row in table.data_rows():
            if is_ticked(table.get(row, "Rollup")):
                out.setdefault(table.text(row, "Project"), []).append(row)
        return out

    @staticmethod
    def targeted_rollup(table: Table, rows: list[list[Any]], empty: str) -> tuple[str, str]:
        """Rollup status and a one-line summary ("RTA0+TGA1 · curation · 2/4") of ticked rows."""
        if not rows:
            return empty, ""
        cols = [c for c, _ in TARGETED_STEP_COLUMNS]
        row_status = [rollup(table.text(r, c) for c in cols) for r in rows]
        runs = sorted({f"RTA{table.text(r, 'RTA')}+TGA{table.text(r, 'TGA')}" for r in rows})
        finished = sum(s in (DONE, NA) for s in row_status)
        failed = [c for c in cols if any(table.text(r, c) == FAILED for r in rows)]
        current = next((c for c in cols if any(table.text(r, c) not in (DONE, NA) for r in rows)), "")
        if failed:
            stage = "failed: " + ", ".join(failed).lower()
        else:
            stage = current.lower() if current else "complete"
        return rollup(row_status), " · ".join([", ".join(runs), stage, f"{finished}/{len(rows)}"])

    def run(self) -> SyncReport:
        self.move_rows()
        self.remove_placeholders()
        self.upsert(self.desired_rows())
        self.update_projects()
        for name, table in self.tables.items():
            self.report.updated_cells[name] = table.flush()
        return self.report


def _ready(untargeted: str, targeted: str) -> bool:
    """Whether a project is ready for its targeted/untargeted review: both rollups done (results uploaded)."""
    return untargeted == DONE and targeted == DONE


def jira_formula(projects_col: dict[str, int], own_col: dict[str, int]) -> RowFormula:
    """Formula that shows the Projects tab's Jira ticket of the row's project as a link.

    *projects_col* and *own_col* map header names to column indices of the
    Projects tab and of the row's own tab.
    """
    if "Jira" not in projects_col or "Project" not in projects_col:
        return RowFormula("")
    p_key, p_jira = col_letter(projects_col["Project"]), col_letter(projects_col["Jira"])
    own = col_letter(own_col["Project"])
    tab = pcfg.TAB_PROJECTS
    lookup = f"XLOOKUP({own}{{row}},'{tab}'!{p_key}:{p_key},'{tab}'!{p_jira}:{p_jira},\"\")"
    return RowFormula(
        f'=LET(j,REGEXREPLACE(TRIM({lookup}&""),"(?i)^usa[ -]*",""),'
        f'IF(REGEXMATCH(j,"^[0-9]+$"),HYPERLINK("{pcfg.JIRA_ISSUE_URL}"&j,j),j))'
    )


def sync_sheet(
    backend: SheetBackend,
    state: ProgressState,
    touched: set[tuple[str, str]],
    record_reclassify: ReclassifyRecorder | None = None,
) -> SyncReport:
    """Apply *state* for the *touched* units to the spreadsheet.

    Also moves rows whose Type was changed in the sheet (recording a
    ``reclassify`` event through *record_reclassify* and applying it to
    *state*) and recomputes every Projects rollup.
    """
    return _Sync(backend, state, touched, record_reclassify).run()


# ---------------------------------------------------------------------------
# Google Sheets backend and tab setup
# ---------------------------------------------------------------------------
class GspreadBackend:
    """:class:`SheetBackend` on a gspread ``Spreadsheet``."""

    def __init__(self, spreadsheet: Any) -> None:
        self.spreadsheet = spreadsheet
        self._sheets = {ws.title: ws for ws in spreadsheet.worksheets()}

    def _ws(self, tab: str) -> Any:
        if tab not in self._sheets:
            raise ValueError(f"Spreadsheet has no tab {tab!r}; run 'metatlas2.sh progress setup-sheet' first.")
        return self._sheets[tab]

    def read(self, tab: str) -> list[list[Any]]:
        from gspread.utils import ValueRenderOption

        return self._ws(tab).get_all_values(value_render_option=ValueRenderOption.formula)

    def insert_rows(self, tab: str, index: int, count: int) -> None:
        """Insert rows and give them the formats and dropdowns of the row below."""
        sheet_id = self._ws(tab).id

        def rows(start: int, end: int) -> dict[str, int]:
            return {"sheetId": sheet_id, "startRowIndex": start, "endRowIndex": end}

        self.spreadsheet.batch_update({"requests": [
            {"insertDimension": {"range": {"sheetId": sheet_id, "dimension": "ROWS",
                                           "startIndex": index, "endIndex": index + count},
                                 "inheritFromBefore": False}},
            {"copyPaste": {"source": rows(index + count, index + count + 1),
                           "destination": rows(index, index + count),
                           "pasteType": "PASTE_FORMAT"}},
        ]})

    def delete_rows(self, tab: str, indices: list[int]) -> None:
        sheet_id = self._ws(tab).id
        self.spreadsheet.batch_update({"requests": [{"deleteDimension": {
            "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": i, "endIndex": i + 1},
        }} for i in sorted(indices, reverse=True)]})

    def write(self, tab: str, cells: list[tuple[int, int, Any]]) -> None:
        data = [{"range": f"'{tab}'!{col_letter(c)}{r + 1}", "values": [[v]]} for r, c, v in cells]
        self.spreadsheet.values_batch_update({"valueInputOption": "USER_ENTERED", "data": data})

    def set_notes(self, tab: str, notes: list[tuple[int, int, str]]) -> None:
        sheet_id = self._ws(tab).id
        self.spreadsheet.batch_update({"requests": [{"updateCells": {
            "rows": [{"values": [{"note": text}]}],
            "fields": "note",
            "start": {"sheetId": sheet_id, "rowIndex": r, "columnIndex": c},
        }} for r, c, text in notes]})


class DryRunBackend:
    """Reads from a real backend; logs writes instead of making them."""

    def __init__(self, inner: SheetBackend, log: Callable[[str], None] = print) -> None:
        self.inner = inner
        self.log = log

    def read(self, tab: str) -> list[list[Any]]:
        return self.inner.read(tab)

    def insert_rows(self, tab: str, index: int, count: int) -> None:
        self.log(f"[dry-run] {tab}: insert {count} row(s) at row {index + 1}")

    def delete_rows(self, tab: str, indices: list[int]) -> None:
        self.log(f"[dry-run] {tab}: delete row(s) {sorted(i + 1 for i in indices)}")

    def write(self, tab: str, cells: list[tuple[int, int, Any]]) -> None:
        for r, c, v in cells:
            self.log(f"[dry-run] {tab}!{col_letter(c)}{r + 1} = {v!r}")

    def set_notes(self, tab: str, notes: list[tuple[int, int, str]]) -> None:
        self.log(f"[dry-run] {tab}: {len(notes)} note(s)")


def _hex_color(value: str) -> dict[str, float]:
    value = value.lstrip("#")
    return {k: int(value[i:i + 2], 16) / 255 for k, i in (("red", 0), ("green", 2), ("blue", 4))}


def setup_spreadsheet(spreadsheet: Any, specs: tuple[TabSpec, ...] = TAB_SPECS, rows: int = 1000) -> list[str]:
    """Create the tracking tabs (idempotent). Returns a list of what was done.

    A missing tab is created with headers, dropdowns, checkboxes, colours,
    a frozen and protected header row and column widths (plus per-owner
    filter views on Projects). An existing tab only gets missing headers
    appended, so people's formatting and column order are kept.
    """
    actions: list[str] = []
    existing = {ws.title: ws for ws in spreadsheet.worksheets()}
    for spec in specs:
        ws = existing.get(spec.name)
        if ws is not None:
            header = [str(h).strip() for h in (ws.row_values(1) or [])]
            missing = [c.name for c in spec.columns if c.name not in header]
            if missing:
                start = len(header)
                if ws.col_count < start + len(missing):
                    ws.add_cols(start + len(missing) - ws.col_count)
                ws.update(range_name=f"{col_letter(start)}1:{col_letter(start + len(missing) - 1)}1",
                          values=[missing])
                actions.append(f"{spec.name}: appended missing columns {missing}")
            else:
                actions.append(f"{spec.name}: exists, unchanged")
            continue
        ws = spreadsheet.add_worksheet(title=spec.name, rows=rows, cols=len(spec.columns))
        ws.update(range_name=f"A1:{col_letter(len(spec.columns) - 1)}1", values=[[c.name for c in spec.columns]])
        spreadsheet.batch_update({"requests": format_requests(ws.id, spec, rows)})
        actions.append(f"{spec.name}: created")
    titles = [ws.title for ws in spreadsheet.worksheets()]
    if "Sheet1" in titles and "Sheet1" not in {s.name for s in specs} and len(titles) > 1:
        spreadsheet.del_worksheet(spreadsheet.worksheet("Sheet1"))
        actions.append("Sheet1: removed")
    return actions


def format_requests(sheet_id: int, spec: TabSpec, rows: int) -> list[dict[str, Any]]:
    """Sheets API requests that format a freshly created tab."""
    requests: list[dict[str, Any]] = [
        {"updateSheetProperties": {"properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": 1}},
                                   "fields": "gridProperties.frozenRowCount"}},
        {"repeatCell": {
            "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1},
            "cell": {"userEnteredFormat": {"textFormat": {"bold": True}, "wrapStrategy": "WRAP",
                                           "backgroundColor": _hex_color("#f1f3f4")}},
            "fields": "userEnteredFormat(textFormat,wrapStrategy,backgroundColor)",
        }},
        {"addProtectedRange": {"protectedRange": {
            "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1},
            "warningOnly": True,
            "description": "Header row: the progress sync finds columns by these names.",
        }}},
    ]
    requests += column_format_requests(sheet_id, spec, rows)
    if spec.name == pcfg.TAB_PROJECTS:
        requests += filter_view_requests(sheet_id, spec)
    return requests


def column_format_requests(sheet_id: int, spec: TabSpec, rows: int,
                           widths: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Widths, dropdowns, checkboxes, clipping and value colours of a tab whose columns are in spec order.

    *widths* overrides the spec's width of some columns.
    """
    requests: list[dict[str, Any]] = []
    colored_ranges = []
    for index, col in enumerate(spec.columns):
        def col_range(start: int, index: int = index) -> dict[str, int]:
            return {"sheetId": sheet_id, "startRowIndex": start, "endRowIndex": rows,
                    "startColumnIndex": index, "endColumnIndex": index + 1}

        requests.append({"updateDimensionProperties": {
            "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": index, "endIndex": index + 1},
            "properties": {"pixelSize": (widths or {}).get(col.name, col.width)}, "fields": "pixelSize",
        }})
        rule = None
        if col.kind in (STATUS, CHOICE):
            rule = {"condition": {"type": "ONE_OF_LIST",
                                  "values": [{"userEnteredValue": v} for v in col.choices]},
                    "showCustomUi": True, "strict": col.owner != "M"}
            # From the header row, so rows inserted at row 2 fall inside the range.
            colored_ranges.append(col_range(0))
        elif col.kind == CHECKBOX:
            rule = {"condition": {"type": "BOOLEAN"}}
        elif col.kind == DATE:
            rule = {"condition": {"type": "DATE_IS_VALID"}, "strict": False}
        if rule is not None:
            requests.append({"setDataValidation": {"range": col_range(1), "rule": rule}})
        if col.name in CLIPPED_COLUMNS:
            requests.append({"repeatCell": {"range": col_range(1),
                                            "cell": {"userEnteredFormat": {"wrapStrategy": "CLIP"}},
                                            "fields": "userEnteredFormat.wrapStrategy"}})
    if colored_ranges:
        for value, (background, text) in VALUE_COLORS.items():
            requests.append({"addConditionalFormatRule": {"index": 0, "rule": {
                "ranges": colored_ranges,
                "booleanRule": {
                    "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": value}]},
                    "format": {"backgroundColor": _hex_color(background),
                               "textFormat": {"foregroundColor": _hex_color(text)}},
                },
            }}})
    return requests


def filter_view_requests(sheet_id: int, spec: TabSpec) -> list[dict[str, Any]]:
    """Per-owner "newest first" filter views of the Projects tab."""
    names = [c.name for c in spec.columns]
    return [{"addFilterView": {"filter": {
        "title": f"{owner} · newest first",
        "range": {"sheetId": sheet_id, "startRowIndex": 0, "startColumnIndex": 0, "endColumnIndex": len(names)},
        "sortSpecs": [{"dimensionIndex": names.index("Acquired"), "sortOrder": "DESCENDING"}],
        "filterSpecs": [{"columnIndex": names.index("Owner"), "filterCriteria": {
            "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": owner}]}}}],
    }}} for owner in pcfg.PROJECTS_TAB_OWNERS]
