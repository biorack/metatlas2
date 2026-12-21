"""Tests for metatlas2.progress.sheet: syncing state to the tracking spreadsheet (fake backend)."""

from __future__ import annotations

from typing import Any

import pytest

from metatlas2.progress import sheet as sh
from metatlas2.progress.events import DONE, FAILED, IN_PROGRESS, NA, NOT_STARTED
from metatlas2.progress.state import ProgressState

PROJECT = "20261207_JGI_PB_511565_Soil_EXP120A_QE-HF_HILICZ_USHXG02306"
OTHER = "20261101_EGSB_JD_500001_Root_EXP1_QE-HF_C18_USHXG00001"
JIRA_LOOKUP = ('=LET(j,REGEXREPLACE(TRIM(XLOOKUP(B2,\'Projects\'!C:C,\'Projects\'!A:A,"")&""),"(?i)^usa[ -]*",""),'
               'IF(REGEXMATCH(j,"^[0-9]+$"),HYPERLINK("https://issues.jgi.doe.gov/browse/USA-"&j,j),j))')
ANALYSES = [
    {"polarity": "NEG", "atlas": "EMA", "category": "REF", "chromatography": "HILICZ"},
    {"polarity": "POS", "atlas": "EMA", "category": "REF", "chromatography": "HILICZ"},
]


class FakeBackend:
    """In-memory spreadsheet that mimics USER_ENTERED writes and row inserts."""

    def __init__(self, specs: tuple[sh.TabSpec, ...] = sh.TAB_SPECS) -> None:
        self.specs = {s.name: s for s in specs}
        self.tabs: dict[str, list[list[Any]]] = {s.name: [list(r) for r in s.header_values()] for s in specs}
        self.notes: dict[str, list[dict[int, str]]] = {s.name: [{} for _ in range(s.header_rows)] for s in specs}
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

    # -- test helpers (columns by name, as the sync finds them) ------------------
    def top(self, tab: str) -> int:
        return self.specs[tab].header_rows

    def columns(self, tab: str) -> dict[str, int]:
        return self.specs[tab].locate(self.tabs[tab][:self.top(tab)])

    def records(self, tab: str) -> list[dict[str, Any]]:
        cols = self.columns(tab)
        return [{name: row[i] for name, i in cols.items()} for row in self.tabs[tab][self.top(tab):]]

    def cell(self, tab: str, row: int, name: str) -> Any:
        """Cell of sheet row *row* (0-based, header rows included)."""
        return self.tabs[tab][row][self.columns(tab)[name]]

    def note(self, tab: str, row: int, name: str) -> str:
        return self.notes[tab][row].get(self.columns(tab)[name], "")

    def _matches(self, tab: str, row: list[Any], match: dict[str, Any]) -> bool:
        cols = self.columns(tab)
        return all(str(row[cols[k]]) == str(v) for k, v in match.items())

    def set_cell(self, tab: str, match: dict[str, Any], name: str, value: Any) -> None:
        rows = [r for r in self.tabs[tab][self.top(tab):] if self._matches(tab, r, match)]
        assert len(rows) == 1, rows
        rows[0][self.columns(tab)[name]] = value

    def delete_where(self, tab: str, **match: Any) -> None:
        """Delete rows like an analyst would."""
        keep = [i for i, r in enumerate(self.tabs[tab])
                if i < self.top(tab) or not self._matches(tab, r, match)]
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
def test_untargeted_rows_per_polarity_and_project_row(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.emit("untargeted", PROJECT, "mzmine", IN_PROGRESS, polarity="NEG")
    h.emit("untargeted", PROJECT, "fbmn", DONE, polarity="POS", link="https://gnps2/status?task=1")
    h.sync()
    neg, pos = h.backend.records("Untargeted")
    assert (neg["Project"], neg["Owner"], neg["Polarity"], pos["Polarity"]) == (PROJECT, "JGI", "NEG", "POS")
    assert neg["MZmine"] == IN_PROGRESS and pos["MZmine"] == NOT_STARTED and pos["FBMN"] == DONE
    assert pos["FBMN link"] == '=HYPERLINK("https://gnps2/status?task=1","open")' and neg["FBMN link"] == ""
    assert neg["in_user_folder"] == pos["in_user_folder"] == "na"
    assert neg["Jira"] == JIRA_LOOKUP and pos["Jira"] == JIRA_LOOKUP.replace("(B2,", "(B3,")
    assert "in-progress" in h.backend.note("Untargeted", 1, "MZmine")
    [proj] = h.backend.records("Projects")
    assert (proj["Owner"], proj["Acquired"], proj["Proposal"], proj["PI"], proj["Chrom"]) == (
        "JGI", "2026-12-07", "511565", "PB", "HILICZ")
    assert proj["Untargeted"] == IN_PROGRESS and proj["Targeted"] == NOT_STARTED
    assert proj["Custom"] == proj["Standards"] == "not yet determined"
    assert proj["Untargeted detail"] == "NEG: 0/3 · POS: 1/3"
    assert proj["Review"] == "not-ready" and proj["Priority"] == "na"
    assert [proj[f"{section} sent"] for section in sh.SECTIONS] == ["no"] * 4


def test_upload_is_shown_on_both_polarity_rows(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.emit("untargeted", PROJECT, "upload", DONE, link="https://drive/zip")
    h.sync()
    rows = h.backend.records("Untargeted")
    assert {(r["Upload"], r["Gdrive link"], r["in_user_folder"]) for r in rows} == {
        (DONE, '=HYPERLINK("https://drive/zip","open")', "no")}


@pytest.mark.parametrize("neg, pos, expected", [
    ((DONE, DONE, DONE), (DONE, IN_PROGRESS, NOT_STARTED), "NEG: 3/3 · POS: 1/3"),
    ((DONE, DONE, NA), (DONE, FAILED, NA), "NEG: 2/2 · POS: error"),
    ((NA, NA, NA), (DONE, NOT_STARTED, NOT_STARTED), "NEG: na · POS: 1/3"),
])
def test_untargeted_detail(h: Harness, neg: tuple[str, ...], pos: tuple[str, ...], expected: str) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    for pol, statuses in (("NEG", neg), ("POS", pos)):
        for step, status in zip(("mzmine", "fbmn", "eb"), statuses):
            if status != NOT_STARTED:
                h.emit("untargeted", PROJECT, step, status, polarity=pol)
    h.sync()
    assert h.backend.records("Projects")[0]["Untargeted detail"] == expected


def test_jira_number_becomes_a_link_and_other_tabs_follow(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.emit("untargeted", OTHER, "discovered", DONE)
    h.sync()
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Jira", 374)
    h.backend.set_cell("Projects", {"Project": OTHER}, "Jira", "USA-12")
    h.sync()
    jira = {r["Project"]: r["Jira"] for r in h.backend.records("Projects")}
    assert jira == {PROJECT: '=HYPERLINK("https://issues.jgi.doe.gov/browse/USA-374","374")',
                    OTHER: '=HYPERLINK("https://issues.jgi.doe.gov/browse/USA-12","12")'}
    # Anything that is not a ticket number is left as typed.
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Jira", "see OTHER")
    h.sync()
    assert h.backend.find("Projects", Project=PROJECT)[0]["Jira"] == "see OTHER"


def test_jira_link_and_formula_helpers() -> None:
    assert sh.jira_link(" usa-0374 ") == '=HYPERLINK("https://issues.jgi.doe.gov/browse/USA-0374","0374")'
    assert sh.jira_link(375.0) == '=HYPERLINK("https://issues.jgi.doe.gov/browse/USA-375","375")'
    assert [sh.jira_link(v) for v in ("", "JGIMET-42", True, "=HYPERLINK(\"x\",\"1\")")] == [None] * 4
    assert sh.is_jira_formula(JIRA_LOOKUP) and sh.is_jira_formula('=XLOOKUP(B2,Projects!B:B,Projects!A:A,"")&""')
    assert not sh.is_jira_formula("374") and not sh.is_jira_formula('=HYPERLINK("x","374")')
    formula = sh.jira_formula({"Jira": 0, "Project": 1}, {"Jira": 0, "Run name": 1, "Project": 2})
    assert formula.template.startswith("=LET(j,REGEXREPLACE(TRIM(XLOOKUP(C{row},'Projects'!B:B,")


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
    assert len(h.backend.records("Untargeted")) == 4  # two polarities per project
    assert [r["Project"] for r in h.backend.records("Projects")] == [PROJECT]


def test_human_columns_survive_and_in_user_folder_transition(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.sync()
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Notes", "waiting on PI")
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Jira", "JGIMET-42")
    h.backend.set_cell("Projects", {"Project": PROJECT}, "PI", "Smith")
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Untargeted sent", "yes")
    h.backend.set_cell("Untargeted", {"Project": PROJECT, "Polarity": "NEG"}, "Jira", "typed over")
    h.emit("untargeted", PROJECT, "upload", DONE, link="https://drive/zip")
    h.sync()
    neg, pos = h.backend.records("Untargeted")
    assert neg["Upload"] == pos["Upload"] == DONE and neg["in_user_folder"] == pos["in_user_folder"] == "no"
    assert neg["Jira"] == "typed over" and pos["Jira"].startswith("=LET(")
    proj = h.backend.records("Projects")[0]
    assert (proj["Notes"], proj["Jira"], proj["PI"], proj["Untargeted sent"]) == (
        "waiting on PI", "JGIMET-42", "Smith", "yes")
    # The analyst moves the zip; later events never reset it.
    h.backend.set_cell("Untargeted", {"Project": PROJECT, "Polarity": "POS"}, "in_user_folder", "yes")
    h.emit("untargeted", PROJECT, "upload", DONE, link="https://drive/zip2")
    h.sync()
    assert h.backend.find("Untargeted", Polarity="POS")[0]["in_user_folder"] == "yes"


def test_new_rows_go_on_top(h: Harness) -> None:
    h.emit("untargeted", OTHER, "discovered", DONE)
    h.sync()
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.sync()
    assert [(r["Project"], r["Polarity"]) for r in h.backend.records("Untargeted")] == [
        (PROJECT, "NEG"), (PROJECT, "POS"), (OTHER, "NEG"), (OTHER, "POS")]
    # Row references are resolved at write time, after the inserts.
    assert h.backend.cell("Untargeted", 1, "Jira") == JIRA_LOOKUP
    assert h.backend.cell("Untargeted", 2, "Jira") == JIRA_LOOKUP.replace("(B2,", "(B3,")


def test_untargeted_rollup_includes_eb_and_review_transition(h: Harness) -> None:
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
    _setup_run(h, 1, custom=True)  # an unfinished custom analysis does not hold up the review
    h.sync()
    proj = h.backend.records("Projects")[0]
    assert (proj["Untargeted"], proj["Targeted"], proj["Custom"]) == (DONE, DONE, IN_PROGRESS)
    assert proj["Review"] == "ready-for-review"
    assert proj["Targeted detail"] == "RTA0+TGA0 · complete · 2/2"
    assert proj["Untargeted detail"] == "NEG: 3/3 · POS: 2/2"
    # Human review is kept on later syncs.
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Review", "reviewed")
    h.emit("untargeted", PROJECT, "upload", DONE)
    h.sync()
    assert h.backend.records("Projects")[0]["Review"] == "reviewed"


def test_ready_for_review_rules() -> None:
    assert sh._ready(DONE, DONE) and sh._ready(DONE, "none to do") and sh._ready("none to do", DONE)
    assert not sh._ready("none to do", "none to do") and not sh._ready(DONE, NOT_STARTED)


def test_untargeted_with_nothing_to_process_is_none_to_do(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    for pol in ("NEG", "POS"):
        for step in ("mzmine", "fbmn", "eb", "gnps2_download"):
            h.emit("untargeted", PROJECT, step, NA, polarity=pol)
    h.sync()
    proj = h.backend.records("Projects")[0]
    assert (proj["Untargeted"], proj["Untargeted sent"], proj["Untargeted detail"]) == (
        "none to do", "na", "NEG: na · POS: na")


def test_custom_status_is_decided_until_custom_rows_exist(h: Harness) -> None:
    h.emit("untargeted", PROJECT, "discovered", DONE)
    h.sync()
    # The supervisor decides: no custom analysis, standards to do.
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Custom", "none to do")
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Standards", "yes (not started)")
    h.sync()
    proj = h.backend.records("Projects")[0]
    assert (proj["Custom"], proj["Custom sent"], proj["Custom detail"]) == ("none to do", "na", "")
    assert (proj["Standards"], proj["Standards sent"]) == ("yes (not started)", "no")
    # A custom run after all: its rollup takes over, and Sent to User goes back to no.
    _setup_run(h, 1, custom=True)
    h.sync()
    proj = h.backend.records("Projects")[0]
    assert (proj["Custom"], proj["Custom sent"]) == (IN_PROGRESS, "no")
    assert proj["Custom detail"] == "RTA0+TGA1 · rt align · 0/2"
    # yes is never changed.
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Custom sent", "yes")
    h.backend.set_cell("Projects", {"Project": PROJECT}, "Custom", "none to do")
    h.emit("targeted", PROJECT, "rt_alignment", FAILED, rta=0, tga=1)
    h.sync()
    proj = h.backend.records("Projects")[0]
    assert (proj["Custom"], proj["Custom sent"]) == (FAILED, "yes")
    assert proj["Custom detail"] == "RTA0+TGA1 · failed: rt align · 0/2"


def test_standards_section_rolls_up_six_stages(h: Harness) -> None:
    h.emit("standards", "std_run_1", "setup", DONE, project=f"{PROJECT}, {OTHER}")
    h.sync()
    # A standards run gives each of its projects a Projects row.
    rows = {r["Project"]: r for r in h.backend.records("Projects")}
    assert set(rows) == {PROJECT, OTHER}
    assert (rows[PROJECT]["Standards"], rows[PROJECT]["Standards detail"]) == (IN_PROGRESS, "annotation · 1/6")
    assert rows[OTHER]["Standards detail"] == "annotation · 1/6"
    h.emit("standards", "std_run_1", "annotation", DONE, annotation_run_id=1)
    h.sync()
    proj = h.backend.find("Projects", Project=PROJECT)[0]
    assert (proj["Standards"], proj["Standards detail"]) == (IN_PROGRESS, "SA1 · annotation review · 2/6")
    # Reviewed, aligned and deposited without a preview: all six stages are finished.
    h.backend.set_cell("Standards", {"Run name": "std_run_1"}, "Annotation Review", "reviewed")
    h.emit("standards", "std_run_1", "rt_alignment", DONE, annotation_run_id=1, alignment_run_id=2)
    h.emit("standards", "std_run_1", "deposit", DONE, annotation_run_id=1, alignment_run_id=2, deposit_id=1)
    h.sync()
    proj = h.backend.find("Projects", Project=PROJECT)[0]
    assert (proj["Standards"], proj["Standards detail"], proj["Standards sent"]) == (
        DONE, "SA1+RTA2+DEP1 · complete · 6/6", "no")
    # A second run of the same project whose alignment failed.
    h.emit("standards", "std_run_2", "setup", DONE, project=PROJECT)
    h.emit("standards", "std_run_2", "rt_alignment", FAILED, annotation_run_id=3)
    h.sync()
    proj = h.backend.find("Projects", Project=PROJECT)[0]
    assert (proj["Standards"], proj["Standards detail"]) == (FAILED, "SA1+RTA2+DEP1, SA3 · failed: rt align · 1/6")
    assert h.backend.find("Projects", Project=OTHER)[0]["Standards"] == DONE


def test_projects_header_has_sections() -> None:
    spec = sh.PROJECTS_SPEC
    groups, labels = spec.header_values()
    assert groups[:3] == ["Jira", "", "Project Details"] and labels[:3] == ["Ticket No.", "Priority", "Project"]
    runs = {group: (start, end) for group, start, end in spec.group_runs()}
    assert list(runs) == ["Jira", "Project Details", "Untargeted", "Targeted", "Custom", "Standards"]
    assert labels[slice(*runs["Targeted"])] == ["Status", "Detail", "Review", "Sent to User"]
    assert labels[slice(*runs["Standards"])] == ["Status", "Detail", "Sent to User"]
    assert labels[runs["Standards"][1]:] == ["Notes", "Pending tasks", "Updated"]
    assert spec.title("Custom") == "Custom › Status" and spec.title("Review") == "Review"


def test_shared_column_names_are_found_by_section(h: Harness) -> None:
    """Swap the Custom and Standards sections in the sheet: values still land under the right section."""
    spec = sh.PROJECTS_SPEC
    groups, labels = spec.header_values()
    runs = {group: (start, end) for group, start, end in spec.group_runs()}
    (c0, c1), (s0, s1) = runs["Custom"], runs["Standards"]
    order = list(range(c0)) + list(range(s0, s1)) + list(range(c0, c1)) + list(range(s1, len(labels)))
    h.backend.tabs["Projects"] = [[groups[i] for i in order], [labels[i] for i in order]]
    _setup_run(h, 0, custom=True)
    h.emit("standards", "std_run_1", "setup", FAILED, project=PROJECT)
    h.sync()
    assert h.backend.tabs["Projects"][0][c0] == "Standards"
    row = h.backend.tabs["Projects"][2]
    assert (row[c0], row[c0 + (s1 - s0)]) == (FAILED, IN_PROGRESS)
    proj = h.backend.records("Projects")[0]
    assert (proj["Standards"], proj["Custom"]) == (FAILED, IN_PROGRESS)


def test_missing_shared_column_is_named_by_section(h: Harness) -> None:
    spec = sh.PROJECTS_SPEC
    groups, labels = spec.header_values()
    start, _ = next((s, e) for g, s, e in spec.group_runs() if g == "Standards")
    labels[start] = "State"
    h.backend.tabs["Projects"] = [groups, labels]
    h.emit("untargeted", PROJECT, "discovered", DONE)
    with pytest.raises(ValueError, match="Standards › Status"):
        h.sync()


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
    assert h.backend.records("Projects")[0]["Targeted detail"] == "RTA0+TGA1 · rt align · 0/2"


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
    assert proj["Custom"] == IN_PROGRESS and proj["Custom detail"].startswith("RTA0+TGA2")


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
    assert moved["Jira"] == JIRA_LOOKUP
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


def test_results_link_and_changes_requested(h: Harness) -> None:
    _setup_run(h, 0)
    h.emit("targeted", PROJECT, "upload", DONE, detail="Results: https://drive/x", link="https://drive/x",
           rta=0, tga=0, polarity="NEG", atlas="EMA")
    h.sync()
    row = h.backend.find("Targeted", Polarity="NEG")[0]
    assert row["Results link"] == '=HYPERLINK("https://drive/x","open")'
    assert row["Analyst"] == "alice" and row["Changes Requested"] == ""
    neg = 1 + [r["Polarity"] for r in h.backend.records("Targeted")].index("NEG")
    assert "Results: https://drive/x" in h.backend.note("Targeted", neg, "Upload")
    # The supervisor's request stays through later events and moves with the row.
    h.backend.set_cell("Targeted", {"Polarity": "NEG"}, "Changes Requested", "recheck glutamine")
    h.emit("targeted", PROJECT, "curation", IN_PROGRESS, rta=0, tga=0, polarity="NEG", atlas="EMA")
    h.sync()
    assert h.backend.find("Targeted", Polarity="NEG")[0]["Changes Requested"] == "recheck glutamine"
    h.backend.set_cell("Targeted", {"Polarity": "NEG"}, "Type", "custom")
    h.sync()
    assert h.backend.find("Custom", Polarity="NEG")[0]["Changes Requested"] == "recheck glutamine"


# ---------------------------------------------------------------------------
# standards
# ---------------------------------------------------------------------------
def test_standards_row_and_review_transition(h: Harness) -> None:
    h.emit("standards", "std_run_1", "setup", DONE, project=PROJECT)
    h.emit("standards", "std_run_1", "annotation", IN_PROGRESS, annotation_run_id=1)
    h.sync()
    [row] = h.backend.records("Standards")
    assert (row["Project"], row["Setup"], row["Annotation"], row["Annotation Review"], row["Annotation version"]) \
        == (PROJECT, DONE, IN_PROGRESS, "not-ready", "1")
    assert row["Jira"] == JIRA_LOOKUP.replace("XLOOKUP(B2,", "XLOOKUP(C2,")
    h.emit("standards", "std_run_1", "annotation", DONE, link="https://drive/std", annotation_run_id=1)
    h.sync()
    assert h.backend.records("Standards")[0]["Annotation Review"] == "ready-for-review"
    h.backend.set_cell("Standards", {"Run name": "std_run_1"}, "Annotation Review", "changes-requested")
    h.emit("standards", "std_run_1", "rt_alignment", DONE, annotation_run_id=1, alignment_run_id=2)
    h.sync()
    row = h.backend.records("Standards")[0]
    assert row["Annotation Review"] == "changes-requested" and row["RT align"] == DONE
    assert row["Results link"] == '=HYPERLINK("https://drive/std","open")'
    assert row["Annotation version"] == "1-2"
    # A deposit preview adds its number, and the deposit keeps it until it reports its own.
    h.emit("standards", "std_run_1", "deposit_preview", DONE, annotation_run_id=1, alignment_run_id=2, deposit_id=4)
    h.sync()
    assert h.backend.records("Standards")[0]["Annotation version"] == "1-2-4"
    h.emit("standards", "std_run_1", "deposit", IN_PROGRESS, annotation_run_id=1, alignment_run_id=2)
    h.sync()
    assert h.backend.records("Standards")[0]["Annotation version"] == "1-2-4"
    # A newer alignment of the same annotation run has no deposit yet.
    h.emit("standards", "std_run_1", "rt_alignment", DONE, annotation_run_id=1, alignment_run_id=3)
    h.sync()
    assert h.backend.records("Standards")[0]["Annotation version"] == "1-3"
    # A newer annotation run that has not been aligned yet.
    h.emit("standards", "std_run_1", "annotation", IN_PROGRESS, annotation_run_id=3)
    h.emit("standards", "std_run_1", "deposit_preview", DONE)
    h.sync()
    row = h.backend.records("Standards")[0]
    assert (row["Annotation version"], row["Deposit Review"]) == ("3", DONE)


@pytest.mark.parametrize(("version", "label"), [
    ("", ""), ("3", "SA3"), ("1-2", "SA1+RTA2"), ("1-2-4", "SA1+RTA2+DEP4"),
])
def test_standards_version_label(version: str, label: str) -> None:
    assert sh.standards_version(version) == label


def test_standards_row_without_project(h: Harness) -> None:
    h.emit("standards", "std_run_2", "setup", IN_PROGRESS)
    h.sync()
    [row] = h.backend.records("Standards")
    assert (row["Project"], row["Annotation version"], row["Annotation Review"]) == ("", "", "not-ready")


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


def test_no_header_looks_like_a_coloured_value() -> None:
    """Colour rules start at the (last) header row and Sheets compares text case-insensitively."""
    values = {v.lower() for v in sh.VALUE_COLORS}
    for spec in sh.TAB_SPECS:
        assert not [c.header for c in spec.columns if c.header.lower() in values], spec.name


def test_format_requests_cover_every_tab() -> None:
    for spec in sh.TAB_SPECS:
        requests = sh.format_requests(7, spec, 100)
        kinds = {next(iter(r)) for r in requests}
        assert {"updateSheetProperties", "addProtectedRange", "setDataValidation"} <= kinds
    project_requests = sh.format_requests(7, sh.PROJECTS_SPEC, 100)
    assert sum("addFilterView" in r for r in project_requests) == len(sh.pcfg.PROJECTS_TAB_OWNERS)
    assert sum("mergeCells" in r for r in project_requests) == 6
    frozen = next(r for r in project_requests if "updateSheetProperties" in r)
    assert frozen["updateSheetProperties"]["properties"]["gridProperties"]["frozenRowCount"] == 2
    validation = next(r for r in project_requests if "setDataValidation" in r)
    assert validation["setDataValidation"]["range"]["startRowIndex"] == 2
