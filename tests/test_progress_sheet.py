"""Tests for metatlas2.progress.sheet: syncing state to the tracking spreadsheet (fake backend)."""

from __future__ import annotations

from typing import Any

import pytest

from metatlas2.progress import sheet as sh
from metatlas2.progress.events import DONE, FAILED, IN_PROGRESS, NA, NOT_STARTED
from metatlas2.progress.state import ProgressState

PROJECT = "20261207_JGI_PB_511565_Soil_EXP120A_QE-HF_HILICZ_USHXG02306"
OTHER = "20261101_EGSB_JD_500001_Root_EXP1_QE-HF_C18_USHXG00001"
ANALYSES = [
    {"polarity": "NEG", "atlas": "EMA", "category": "REF", "chromatography": "HILICZ"},
    {"polarity": "POS", "atlas": "EMA", "category": "REF", "chromatography": "HILICZ"},
]


class FakeBackend:
    """In-memory spreadsheet that mimics USER_ENTERED writes and row inserts."""

    def __init__(self, specs: tuple[sh.TabSpec, ...] = sh.TAB_SPECS) -> None:
        self.tabs: dict[str, list[list[Any]]] = {s.name: [[c.name for c in s.columns]] for s in specs}
        self.notes: dict[str, list[dict[int, str]]] = {s.name: [{}] for s in specs}
        self.calls: list[tuple[str, str]] = []

    def read(self, tab: str) -> list[list[Any]]:
        return [list(r) for r in self.tabs[tab]]

    def insert_rows(self, tab: str, index: int, count: int) -> None:
        self.calls.append(("insert", tab))
        width = len(self.tabs[tab][0])
        for _ in range(count):
            self.tabs[tab].insert(index, [""] * width)
            self.notes[tab].insert(index, {})

    def delete_rows(self, tab: str, indices: list[int]) -> None:
        self.calls.append(("delete", tab))
        for i in sorted(indices, reverse=True):
            del self.tabs[tab][i]
            del self.notes[tab][i]

    def write(self, tab: str, cells: list[tuple[int, int, Any]]) -> None:
        self.calls.append(("write", tab))
        for r, c, v in cells:
            if isinstance(v, str) and v.startswith("'"):
                v = v[1:]
            self.tabs[tab][r][c] = v

    def set_notes(self, tab: str, notes: list[tuple[int, int, str]]) -> None:
        for r, c, text in notes:
            self.notes[tab][r][c] = text

    # -- test helpers --------------------------------------------------------
    def records(self, tab: str) -> list[dict[str, Any]]:
        header = self.tabs[tab][0]
        return [dict(zip(header, row)) for row in self.tabs[tab][1:]]

    def cell(self, tab: str, row: int, name: str) -> Any:
        return self.tabs[tab][row][self.tabs[tab][0].index(name)]

    def set_cell(self, tab: str, match: dict[str, Any], name: str, value: Any) -> None:
        header = self.tabs[tab][0]
        rows = [r for r in self.tabs[tab][1:] if all(str(r[header.index(k)]) == str(v) for k, v in match.items())]
        assert len(rows) == 1, rows
        rows[0][header.index(name)] = value

    def delete_where(self, tab: str, **match: Any) -> None:
        """Delete rows like an analyst would."""
        header = self.tabs[tab][0]
        keep = [i for i, r in enumerate(self.tabs[tab])
                if i == 0 or not all(str(r[header.index(k)]) == str(v) for k, v in match.items())]
        self.tabs[tab] = [self.tabs[tab][i] for i in keep]
        self.notes[tab] = [self.notes[tab][i] for i in keep]

    def find(self, tab: str, **match: Any) -> list[dict[str, Any]]:
        return [r for r in self.records(tab) if all(str(r[k]) == str(v) for k, v in match.items())]


class Harness:
    """State + fake sheet; ``emit`` applies events, ``sync`` runs the sheet sync on what they touched."""

    def __init__(self) -> None:
        self.state = ProgressState()
        self.backend = FakeBackend()
        self.touched: set[tuple[str, str]] = set()
        self.clock = 0
        self.reclassified: list[tuple[str, dict]] = []

    def emit(self, workflow: str, unit: str, step: str, status: str, detail: str | None = None,
             link: str | None = None, **scope: Any) -> None:
        self.clock += 1
        ts = f"2026-12-18T{10 + self.clock // 3600:02d}:{self.clock // 60 % 60:02d}:{self.clock % 60:02d}.000000Z"
        event = {"workflow": workflow, "unit": unit, "step": step, "status": status, "ts": ts,
                 "user": "alice", "scope": scope, "detail": detail, "link": link}
        self.touched |= self.state.apply(event, f"{ts}_{self.clock}.json")

    def sync(self) -> sh.SyncReport:
        def recorder(project: str, scope: dict) -> None:
            self.reclassified.append((project, scope))
            return None

        report = sh.sync_sheet(self.backend, self.state, self.touched, recorder)
        self.touched = set()
        return report


@pytest.fixture
def h() -> Harness:
    return Harness()


def _setup_run(h: Harness, tga: int, rta: int = 0, **scope: Any) -> None:
    h.emit("targeted", PROJECT, "setup", IN_PROGRESS, rta=rta, tga=tga, **scope)
    h.emit("targeted", PROJECT, "setup", DONE, rta=rta, tga=tga, analyses=ANALYSES, **scope)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def test_rollup_rules() -> None:
    assert sh.rollup([]) == NA
    assert sh.rollup([NA, NA]) == NA
    assert sh.rollup([DONE, NA]) == DONE
    assert sh.rollup([DONE, NOT_STARTED]) == IN_PROGRESS
    assert sh.rollup([NOT_STARTED, NA]) == NOT_STARTED
    assert sh.rollup([DONE, FAILED, IN_PROGRESS]) == FAILED


def test_col_letter_and_norm() -> None:
    assert [sh.col_letter(i) for i in (0, 25, 26, 27, 701, 702)] == ["A", "Z", "AA", "AB", "ZZ", "AAA"]
    assert sh.norm(True) == "TRUE" and sh.norm("false") == "FALSE" and sh.norm(2.0) == "2" and sh.norm(None) == ""


# ---------------------------------------------------------------------------
# untargeted + projects
# ---------------------------------------------------------------------------
def test_untargeted_row_and_project_row(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.emit("untargeted", PROJECT, "mzmine", IN_PROGRESS, polarity="NEG")
    h.emit("untargeted", PROJECT, "fbmn", DONE, polarity="POS", link="https://gnps2/status?task=1")
    h.sync()
    [row] = h.backend.records("Untargeted")
    assert row["Project"] == PROJECT and row["Owner"] == "JGI"
    assert row["MZmine NEG"] == IN_PROGRESS and row["MZmine POS"] == NOT_STARTED and row["FBMN POS"] == DONE
    assert row["FBMN POS link"] == '=HYPERLINK("https://gnps2/status?task=1","open")'
    assert row["in_user_folder"] == "na"
    assert row["Jira"] == "=XLOOKUP(B2,'Projects'!B:B,'Projects'!A:A,\"\")&\"\""
    assert "in-progress" in h.backend.notes["Untargeted"][1][h.backend.tabs["Untargeted"][0].index("MZmine NEG")]
    [proj] = h.backend.records("Projects")
    assert (proj["Owner"], proj["Acquired"], proj["Proposal"], proj["Chrom"]) == ("JGI", "2026-12-07", "511565",
                                                                                 "HILICZ")
    assert proj["Untargeted"] == IN_PROGRESS and proj["Targeted"] == NOT_STARTED and proj["Custom Analysis"] == NA
    assert proj["Reviewed"] == "not-ready"


def test_units_without_origin_get_no_rows(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "mzmine", DONE, polarity="NEG")
    h.emit("targeted", PROJECT, "curation", DONE, rta=0, tga=0, polarity="NEG", atlas="EMA")
    h.sync()
    assert h.backend.records("Untargeted") == [] and h.backend.records("Projects") == []
    assert h.backend.records("Targeted") == []


def test_projects_tab_owner_filter(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sh.pcfg, "PROJECTS_TAB_OWNERS", ("JGI",))
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.emit("untargeted", OTHER, "discovered", DONE)
    h.sync()
    assert len(h.backend.records("Untargeted")) == 2
    assert [r["Project"] for r in h.backend.records("Projects")] == [PROJECT]


def test_human_columns_survive_and_in_user_folder_transition(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.sync()
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Notes", "waiting on PI")
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Jira", "JGIMET-42")
    h.backend.set_cell("Untargeted", {"Project": PROJECT}, "Jira", "typed over")
    h.emit("untargeted", PROJECT, "upload", DONE, link="https://drive/zip")
    h.sync()
    [row] = h.backend.records("Untargeted")
    assert row["Upload"] == DONE and row["in_user_folder"] == "no" and row["Jira"] == "typed over"
    assert h.backend.records("Projects")[0]["Notes"] == "waiting on PI"
    assert h.backend.records("Projects")[0]["Jira"] == "JGIMET-42"
    # The analyst moves the zip; later events never reset it.
    h.backend.set_cell("Untargeted", {"Project": PROJECT}, "in_user_folder", "yes")
    h.emit("untargeted", PROJECT, "upload", DONE, link="https://drive/zip2")
    h.sync()
    assert h.backend.records("Untargeted")[0]["in_user_folder"] == "yes"


def test_new_rows_go_on_top(h: Harness) -> None:
    h.emit("untargeted", OTHER, "discovered", DONE)
    h.sync()
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.sync()
    assert [r["Project"] for r in h.backend.records("Untargeted")] == [PROJECT, OTHER]
    # The older row's Jira formula followed it down (row refs are resolved at write time).
    assert h.backend.cell("Untargeted", 1, "Jira").startswith("=XLOOKUP(B2,")


def test_untargeted_rollup_includes_eb_and_reviewed_transition(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    for step in ("mzmine", "fbmn", "gnps2_download"):
        for pol in ("NEG", "POS"):
            h.emit("untargeted", PROJECT, step, DONE, polarity=pol)
    h.emit("untargeted", PROJECT, "upload", DONE)
    h.emit("untargeted", PROJECT, "eb", IN_PROGRESS, polarity="NEG")
    h.emit("untargeted", PROJECT, "eb", NA, polarity="POS")
    h.sync()
    assert h.backend.records("Projects")[0]["Untargeted"] == IN_PROGRESS
    h.emit("untargeted", PROJECT, "eb", DONE, polarity="NEG")
    _setup_run(h, 0)
    for step in ("rt_alignment",):
        h.emit("targeted", PROJECT, step, DONE, rta=0, tga=0)
    for pol in ("NEG", "POS"):
        for step in ("auto_id", "curation", "summary", "upload"):
            h.emit("targeted", PROJECT, step, DONE, rta=0, tga=0, polarity=pol, atlas="EMA")
    h.sync()
    proj = h.backend.records("Projects")[0]
    assert (proj["Untargeted"], proj["Targeted"], proj["Custom Analysis"]) == (DONE, DONE, NA)
    assert proj["Reviewed"] == "ready-for-review"
    assert proj["Targeted detail"] == "RTA0/TGA0 · complete · 2/2 done"
    # Human review is kept on later syncs.
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Reviewed", "reviewed")
    h.emit("untargeted", PROJECT, "upload", DONE)
    h.sync()
    assert h.backend.records("Projects")[0]["Reviewed"] == "reviewed"


# ---------------------------------------------------------------------------
# targeted / custom
# ---------------------------------------------------------------------------
def test_each_run_gets_rows_and_newest_is_ticked(h: Harness) -> None:
    _setup_run(h, 0)
    h.sync()
    rows = h.backend.records("Targeted")
    assert [(r["TGA"], r["Polarity"], r["Rollup"], r["Type"]) for r in rows] == [
        (0, "NEG", True, "standard"), (0, "POS", True, "standard")]
    assert rows[0]["Setup"] == DONE and rows[0]["Curation"] == NOT_STARTED
    _setup_run(h, 1)
    h.sync()
    ticks = {(r["TGA"], r["Polarity"]): r["Rollup"] for r in h.backend.records("Targeted")}
    assert ticks == {(1, "NEG"): True, (1, "POS"): True, (0, "NEG"): False, (0, "POS"): False}
    assert [r["TGA"] for r in h.backend.records("Targeted")][:2] == [1, 1]
    assert h.backend.records("Projects")[0]["Targeted detail"].startswith("RTA0/TGA1 · rt align · 0/2 done")


def test_manual_tick_persists_until_newer_run(h: Harness) -> None:
    _setup_run(h, 0)
    _setup_run(h, 1)
    h.sync()
    h.backend.set_cell("Targeted", {"TGA": 1, "Polarity": "NEG"}, "Rollup", False)
    h.backend.set_cell("Targeted", {"TGA": 0, "Polarity": "NEG"}, "Rollup", True)
    h.emit("targeted", PROJECT, "curation", DONE, rta=0, tga=1, polarity="NEG", atlas="EMA")
    h.emit("targeted", PROJECT, "curation", DONE, rta=0, tga=0, polarity="NEG", atlas="EMA")
    h.sync()
    assert h.backend.find("Targeted", TGA=0, Polarity="NEG")[0]["Rollup"] is True
    assert h.backend.find("Targeted", TGA=1, Polarity="NEG")[0]["Rollup"] is False
    _setup_run(h, 2)
    h.sync()
    assert [r["TGA"] for r in h.backend.records("Targeted") if r["Rollup"] is True] == [2, 2]


def test_recreated_older_row_does_not_steal_tick(h: Harness) -> None:
    _setup_run(h, 0)
    _setup_run(h, 1)
    h.sync()
    h.backend.delete_where("Targeted", TGA=0, Polarity="NEG")
    h.emit("targeted", PROJECT, "curation", IN_PROGRESS, rta=0, tga=0, polarity="NEG", atlas="EMA")
    h.sync()
    assert h.backend.find("Targeted", TGA=0, Polarity="NEG")[0]["Rollup"] is False
    assert h.backend.find("Targeted", TGA=1, Polarity="NEG")[0]["Rollup"] is True


def test_deleted_row_is_not_readded_by_sibling_activity(h: Harness) -> None:
    _setup_run(h, 0)
    h.sync()
    h.backend.delete_where("Targeted", Polarity="POS")
    h.emit("targeted", PROJECT, "curation", DONE, rta=0, tga=0, polarity="NEG", atlas="EMA")
    h.sync()
    assert [r["Polarity"] for r in h.backend.records("Targeted")] == ["NEG"]
    h.emit("targeted", PROJECT, "curation", IN_PROGRESS, rta=0, tga=0, polarity="POS", atlas="EMA")
    h.sync()
    assert sorted(r["Polarity"] for r in h.backend.records("Targeted")) == ["NEG", "POS"]


def test_custom_flag_rows_go_to_custom_tab(h: Harness) -> None:
    _setup_run(h, 0)
    _setup_run(h, 2, custom=True)
    h.sync()
    assert {r["TGA"] for r in h.backend.records("Targeted")} == {0}
    custom = h.backend.records("Custom")
    assert {(r["TGA"], r["Type"], r["Rollup"]) for r in custom} == {(2, "custom", True)}
    proj = h.backend.records("Projects")[0]
    assert proj["Custom Analysis"] == IN_PROGRESS and proj["Custom detail"].startswith("RTA0/TGA2")


def test_type_change_in_sheet_moves_row_and_reticks_source(h: Harness) -> None:
    _setup_run(h, 0)
    _setup_run(h, 1)
    h.emit("targeted", PROJECT, "rt_alignment", DONE, rta=0, tga=1)
    h.sync()
    h.backend.set_cell("Targeted", {"TGA": 1, "Polarity": "NEG"}, "Type", "custom")
    report = h.sync()
    assert report.moved == [f"{PROJECT} 0 1 NEG EMA"]
    assert h.reclassified == [(PROJECT, {"rta": 0, "tga": 1, "polarity": "NEG", "atlas": "EMA", "type": "custom"})]
    [moved] = h.backend.records("Custom")
    assert (moved["TGA"], moved["Type"], moved["Rollup"], moved["RT align"]) == (1, "custom", True, DONE)
    assert moved["Jira"].startswith("=XLOOKUP(B2,")
    assert h.backend.notes["Custom"][1]  # hover notes regenerated from state
    targeted = {(r["TGA"], r["Polarity"]): r["Rollup"] for r in h.backend.records("Targeted")}
    assert targeted == {(1, "POS"): True, (0, "NEG"): True, (0, "POS"): False}
    # Later events for that analysis land on Custom.
    h.emit("targeted", PROJECT, "curation", DONE, rta=0, tga=1, polarity="NEG", atlas="EMA")
    h.sync()
    assert h.backend.find("Custom", TGA=1)[0]["Curation"] == DONE
    assert not h.backend.find("Targeted", TGA=1, Polarity="NEG")


def test_set_type_event_moves_whole_run(h: Harness) -> None:
    _setup_run(h, 3)
    h.sync()
    h.emit("targeted", PROJECT, "reclassify", DONE, rta=0, tga=3, type="custom")
    h.sync()
    assert h.backend.records("Targeted") == []
    assert {r["Polarity"] for r in h.backend.records("Custom")} == {"NEG", "POS"}


def test_placeholder_row_replaced_once_analyses_known(h: Harness) -> None:
    h.emit("targeted", PROJECT, "setup", FAILED, detail="ValueError: bad config", rta=0, tga=0)
    h.sync()
    [row] = h.backend.records("Targeted")
    assert (row["Polarity"], row["Setup"], row["Rollup"]) == ("", FAILED, True)
    assert h.backend.records("Projects")[0]["Targeted"] == FAILED
    h.emit("targeted", PROJECT, "setup", DONE, rta=0, tga=0, analyses=ANALYSES)
    report = h.sync()
    assert report.deleted_placeholders == 1
    assert sorted(r["Polarity"] for r in h.backend.records("Targeted")) == ["NEG", "POS"]


def test_release_note_and_results_link(h: Harness) -> None:
    _setup_run(h, 0)
    h.emit("targeted", PROJECT, "upload", DONE, detail="Results: https://drive/x", link="https://drive/x",
           rta=0, tga=0, polarity="NEG", atlas="EMA")
    h.sync()
    row = h.backend.find("Targeted", Polarity="NEG")[0]
    assert row["Release note"] == "Results: https://drive/x"
    assert row["Results link"] == '=HYPERLINK("https://drive/x","open")'
    assert row["Analyst"] == "alice"


# ---------------------------------------------------------------------------
# standards
# ---------------------------------------------------------------------------
def test_standards_row_and_review_transition(h: Harness) -> None:
    h.emit("standards", "std_run_1", "setup", DONE)
    h.emit("standards", "std_run_1", "annotation", IN_PROGRESS, annotation_run_id=1)
    h.sync()
    [row] = h.backend.records("Standards")
    assert (row["Setup"], row["Annotation"], row["Review"], row["Annotation run"]) == (DONE, IN_PROGRESS,
                                                                                        "not-ready", 1)
    h.emit("standards", "std_run_1", "annotation", DONE, link="https://drive/std", annotation_run_id=1)
    h.sync()
    assert h.backend.records("Standards")[0]["Review"] == "ready-for-review"
    h.backend.set_cell("Standards", {"Run name": "std_run_1"}, "Review", "changes-requested")
    h.emit("standards", "std_run_1", "rt_alignment", DONE)
    h.sync()
    row = h.backend.records("Standards")[0]
    assert row["Review"] == "changes-requested" and row["RT align"] == DONE
    assert row["Results link"] == '=HYPERLINK("https://drive/std","open")'


# ---------------------------------------------------------------------------
# sheet layout
# ---------------------------------------------------------------------------
def test_reordered_and_extra_columns(h: Harness) -> None:
    header = h.backend.tabs["Targeted"][0]
    reordered = list(reversed(header)) + ["My column"]
    h.backend.tabs["Targeted"] = [reordered]
    _setup_run(h, 0)
    h.sync()
    rows = h.backend.records("Targeted")
    assert {(r["Polarity"], r["Setup"], r["My column"]) for r in rows} == {("NEG", DONE, ""), ("POS", DONE, "")}


def test_missing_required_header_raises(h: Harness) -> None:
    h.backend.tabs["Untargeted"][0].remove("Upload")
    h.emit("untargeted", PROJECT, "discovered", DONE)
    with pytest.raises(ValueError, match="missing required columns"):
        h.sync()


def test_no_writes_when_nothing_changed(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.sync()
    h.backend.calls.clear()
    report = h.sync()
    assert h.backend.calls == [] and report.summary() == "no changes"


def test_dry_run_backend_writes_nothing(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    lines: list[str] = []
    sh.sync_sheet(sh.DryRunBackend(h.backend, lines.append), h.state, h.touched)
    assert h.backend.records("Untargeted") == [] and any("insert" in line for line in lines)


def test_format_requests_cover_every_tab() -> None:
    for spec in sh.TAB_SPECS:
        requests = sh.format_requests(7, spec, 100)
        kinds = {next(iter(r)) for r in requests}
        assert {"updateSheetProperties", "addProtectedRange", "setDataValidation"} <= kinds
    project_requests = sh.format_requests(7, sh.PROJECTS_SPEC, 100)
    assert sum("addFilterView" in r for r in project_requests) == len(sh.pcfg.PROJECTS_TAB_OWNERS)
