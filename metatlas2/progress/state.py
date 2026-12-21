"""Fold progress events into the current state of every tracked job.

The state is a JSON file (``<progress_dir>/state.json``) written only by
``progress sync``. For every step it keeps the latest event (by timestamp,
then file name), so folding is idempotent and independent of event order.

Units and their steps:

* **untargeted** (one per project): ``discovered``, ``upload`` and, per
  polarity, ``mzmine``, ``fbmn``, ``eb``, ``gnps2_download``.
* **targeted** runs (project, RTA, TGA): ``setup``, ``rt_alignment``, plus
  per analysis (polarity, atlas) ``auto_id``, ``curation``, ``summary``,
  ``upload``. ``reclassify`` events move an analysis (or a whole run) between
  the Targeted and Custom tabs.
* **standards** (one per standards run): ``setup`` (its scope names the
  input CSV's ``project_name`` values as ``project``), ``annotation``,
  ``rt_alignment``, ``deposit_preview``, ``deposit``. Step records keep the
  ``annotation_run_id``, ``alignment_run_id`` and ``deposit_id`` they worked
  on (the run's ``annotation_run_N/rt_alignment_M/deposit_K`` folders).

Only units with an *origin* event (untargeted ``discovered``, targeted and
standards ``setup``) produce sheet rows, so jobs that started before
tracking went live never appear half-filled. A project gets a Projects row
once any of its untargeted, targeted or standards units has one.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

STATE_VERSION = 1

POLARITIES = ("NEG", "POS")
UNTARGETED_POLARITY_STEPS = ("mzmine", "fbmn", "eb", "gnps2_download")
UNTARGETED_PROJECT_STEPS = ("discovered", "upload")
TARGETED_RUN_STEPS = ("setup", "rt_alignment")
TARGETED_ANALYSIS_STEPS = ("auto_id", "curation", "summary", "upload")
STANDARDS_STEPS = ("setup", "annotation", "rt_alignment", "deposit_preview", "deposit")
ORIGIN_STEP = {"untargeted": "discovered", "targeted": "setup", "standards": "setup"}

#: Months this far back (or more) are closed once all their files are processed.
_CLOSE_MONTHS_AFTER = 2


def normalize_polarity(value: Any) -> str:
    text = str(value or "").strip().upper()
    if text.startswith("NEG"):
        return "NEG"
    if text.startswith("POS"):
        return "POS"
    return text


def parse_project_name(name: str) -> dict[str, str]:
    """Leniently split a project name into the fields the sheet shows."""
    parts = str(name).split("_")

    def part(i: int) -> str:
        return parts[i] if len(parts) > i else ""

    date = part(0)
    acquired = f"{date[:4]}-{date[4:6]}-{date[6:8]}" if len(date) == 8 and date.isdigit() else ""
    return {
        "acquired": acquired,
        "owner": part(1).upper(),
        "pi": part(2),
        "proposal": part(3),
        "chromatography": part(7),
    }


def split_projects(value: Any) -> list[str]:
    """Project names in a standards run's ``project`` (comma-separated)."""
    return [p.strip() for p in str(value or "").split(",") if p.strip()]


def run_key(project: str, rta: Any, tga: Any) -> str:
    return f"{project}|{int(rta)}|{int(tga)}"


def analysis_key(project: str, rta: Any, tga: Any, polarity: str, atlas: str) -> str:
    return f"{run_key(project, rta, tga)}|{normalize_polarity(polarity)}|{atlas}"


def _order(rec: dict[str, Any]) -> tuple[str, str]:
    return (rec.get("ts") or "", rec.get("file") or "")


def _newer(new: dict[str, Any], old: dict[str, Any] | None) -> bool:
    return old is None or _order(new) > _order(old)


def _record_of(event: dict[str, Any], file_name: str) -> dict[str, Any]:
    return {
        "status": event["status"],
        "ts": event.get("ts") or "",
        "user": event.get("user") or "",
        "detail": event.get("detail"),
        "link": event.get("link"),
        "file": file_name,
        "source": event.get("source") or "live",
    }


def _set_step(steps: dict[str, Any], name: str, rec: dict[str, Any]) -> bool:
    if _newer(rec, steps.get(name)):
        steps[name] = rec
        return True
    return False


@dataclass
class TargetedRow:
    """One analysis of one targeted run, as shown on the Targeted/Custom tabs."""

    project: str
    rta: int
    tga: int
    polarity: str
    atlas: str
    category: str
    chromatography: str
    type: str
    steps: dict[str, dict[str, Any]] = field(default_factory=dict)
    setup_ts: str = ""

    @property
    def key(self) -> str:
        return analysis_key(self.project, self.rta, self.tga, self.polarity, self.atlas)

    @property
    def analysis(self) -> tuple[str, str, str]:
        """The analysis this row is an attempt of (RTA/TGA aside)."""
        return (self.project, self.polarity, self.atlas)


class ProgressState:
    """Current state of every tracked unit (see module docstring)."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        data = data or {}
        self.data: dict[str, Any] = {
            "v": STATE_VERSION,
            "processed": dict(data.get("processed") or {}),
            "complete_months": list(data.get("complete_months") or []),
            "untargeted": dict(data.get("untargeted") or {}),
            "targeted_runs": dict(data.get("targeted_runs") or {}),
            "targeted_analyses": dict(data.get("targeted_analyses") or {}),
            "standards": dict(data.get("standards") or {}),
        }

    # -- persistence -----------------------------------------------------------
    @classmethod
    def load(cls, path: str | os.PathLike) -> "ProgressState":
        path = Path(path)
        if not path.exists():
            return cls()
        with open(path) as fh:
            return cls(json.load(fh))

    def save(self, path: str | os.PathLike) -> None:
        path = Path(path)
        tmp = path.with_name(f".{path.name}.tmp")
        with open(tmp, "w") as fh:
            json.dump(self.data, fh, sort_keys=True)
        try:
            os.chmod(tmp, 0o664)
        except OSError:
            pass
        os.replace(tmp, path)

    # -- event files -------------------------------------------------------------
    def new_event_files(self, events_dir: str | os.PathLike) -> list[tuple[str, Path]]:
        """Unprocessed event files as ``(month, path)``, oldest first."""
        events_dir = Path(events_dir)
        if not events_dir.is_dir():
            return []
        complete = set(self.data["complete_months"])
        found: list[tuple[str, Path]] = []
        for year_dir in sorted(p for p in events_dir.iterdir() if p.is_dir()):
            for month_dir in sorted(p for p in year_dir.iterdir() if p.is_dir()):
                month = f"{year_dir.name}/{month_dir.name}"
                if month in complete:
                    continue
                seen = set(self.data["processed"].get(month, []))
                for path in month_dir.glob("*.json"):
                    if not path.name.startswith(".") and path.name not in seen:
                        found.append((month, path))
        found.sort(key=lambda item: item[1].name)
        return found

    def mark_processed(self, month: str, names: Iterable[str]) -> None:
        current = set(self.data["processed"].get(month, []))
        current.update(names)
        self.data["processed"][month] = sorted(current)

    def close_old_months(self, events_dir: str | os.PathLike, now: datetime | None = None) -> None:
        """Stop listing months that are old and fully processed."""
        now = now or datetime.now(timezone.utc)
        cutoff = now.year * 12 + now.month - 1 - _CLOSE_MONTHS_AFTER
        for month in list(self.data["processed"]):
            year, mon = (int(x) for x in month.split("/"))
            if year * 12 + mon - 1 > cutoff:
                continue
            folder = Path(events_dir) / month
            names = {p.name for p in folder.glob("*.json") if not p.name.startswith(".")} if folder.is_dir() else set()
            if names <= set(self.data["processed"][month]):
                self.data["complete_months"].append(month)
                del self.data["processed"][month]

    # -- folding ---------------------------------------------------------------
    def apply(self, event: dict[str, Any], file_name: str) -> set[tuple[str, str]]:
        """Fold one event in. Returns the units it touched, as ``(kind, key)``.

        Kinds: ``untargeted`` / ``standards`` / ``project`` (key: name),
        ``run`` (key: :func:`run_key`; a run-level targeted event, which
        concerns all of the run's rows) and ``analysis`` (key:
        :func:`analysis_key`; an event for one row).
        """
        workflow = event["workflow"]
        if workflow == "untargeted":
            return self._apply_untargeted(event, file_name)
        if workflow == "targeted":
            return self._apply_targeted(event, file_name)
        if workflow == "standards":
            return self._apply_standards(event, file_name)
        return set()

    def _apply_untargeted(self, event: dict[str, Any], file_name: str) -> set[tuple[str, str]]:
        project = event["unit"]
        entry = self.data["untargeted"].setdefault(project, {"origin": False, "steps": {}})
        rec = _record_of(event, file_name)
        step = event["step"]
        polarity = normalize_polarity(event["scope"].get("polarity"))
        name = f"{step}:{polarity}" if polarity in POLARITIES else step
        if step == ORIGIN_STEP["untargeted"]:
            entry["origin"] = True
        _set_step(entry["steps"], name, rec)
        return {("untargeted", project), ("project", project)}

    def _apply_targeted(self, event: dict[str, Any], file_name: str) -> set[tuple[str, str]]:
        project = event["unit"]
        scope = event["scope"]
        if scope.get("rta") is None or scope.get("tga") is None:
            return set()
        rkey = run_key(project, scope["rta"], scope["tga"])
        run = self.data["targeted_runs"].setdefault(rkey, {
            "project": project, "rta": int(scope["rta"]), "tga": int(scope["tga"]),
            "origin": False, "custom": False, "analyses": [], "steps": {}, "type_override": None,
        })
        rec = _record_of(event, file_name)
        step = event["step"]
        # Run-level events touch every row of the run; analysis-level events only
        # their own row, so rows an analyst deleted are not re-created by activity
        # on a sibling analysis.
        touched: set[tuple[str, str]] = {("project", project)}
        has_analysis = bool(scope.get("polarity")) and bool(scope.get("atlas"))

        if "custom" in scope and (step == "setup" or not has_analysis):
            run["custom"] = bool(scope["custom"])
        if step == "setup":
            run["origin"] = True
            run.setdefault("setup_ts", rec["ts"])
            for analysis in scope.get("analyses") or []:
                item = {
                    "polarity": normalize_polarity(analysis.get("polarity")),
                    "atlas": str(analysis.get("atlas") or ""),
                    "category": str(analysis.get("category") or ""),
                    "chromatography": str(analysis.get("chromatography") or ""),
                }
                if item["polarity"] and item["atlas"] and item not in run["analyses"]:
                    run["analyses"].append(item)

        if step == "reclassify":
            rec["type"] = "custom" if str(scope.get("type")).lower() == "custom" else "standard"
            if has_analysis:
                analysis = self._analysis_entry(project, scope)
                if _newer(rec, analysis.get("type_override")):
                    analysis["type_override"] = rec
                touched.add(("analysis", analysis_key(project, scope["rta"], scope["tga"],
                                                      scope["polarity"], scope["atlas"])))
            else:
                if _newer(rec, run.get("type_override")):
                    run["type_override"] = rec
                touched.add(("run", rkey))
            return touched

        if has_analysis:
            analysis = self._analysis_entry(project, scope)
            _set_step(analysis["steps"], step, rec)
            touched.add(("analysis", analysis_key(project, scope["rta"], scope["tga"],
                                                  scope["polarity"], scope["atlas"])))
        else:
            _set_step(run["steps"], step, rec)
            touched.add(("run", rkey))
        return touched

    def _analysis_entry(self, project: str, scope: dict[str, Any]) -> dict[str, Any]:
        akey = analysis_key(project, scope["rta"], scope["tga"], scope["polarity"], scope["atlas"])
        entry = self.data["targeted_analyses"].setdefault(akey, {
            "project": project, "rta": int(scope["rta"]), "tga": int(scope["tga"]),
            "polarity": normalize_polarity(scope["polarity"]), "atlas": str(scope["atlas"]),
            "category": "", "chromatography": "", "steps": {}, "type_override": None,
        })
        if scope.get("category"):
            entry["category"] = str(scope["category"])
        if scope.get("chromatography"):
            entry["chromatography"] = str(scope["chromatography"])
        return entry

    def _apply_standards(self, event: dict[str, Any], file_name: str) -> set[tuple[str, str]]:
        name = event["unit"]
        entry = self.data["standards"].setdefault(name, {"origin": False, "steps": {}, "meta": {}})
        rec = _record_of(event, file_name)
        step = event["step"]
        if step == ORIGIN_STEP["standards"]:
            entry["origin"] = True
            entry["meta"].setdefault("analyst", rec["user"])
        if event["scope"].get("project"):
            entry["meta"]["project"] = str(event["scope"]["project"])
        for field_name in ("annotation_run_id", "alignment_run_id", "deposit_id"):
            value = event["scope"].get(field_name)
            if value is not None:
                rec[field_name] = int(value)  # the run combination this step worked on
                previous = entry["meta"].get(field_name)
                if previous is None or int(value) >= int(previous):
                    entry["meta"][field_name] = int(value)
        _set_step(entry["steps"], step, rec)
        return {("standards", name)} | {("project", p) for p in split_projects(entry["meta"].get("project"))}

    # -- derived views -----------------------------------------------------------
    def untargeted(self, project: str) -> dict[str, Any] | None:
        entry = self.data["untargeted"].get(project)
        return entry if entry and entry.get("origin") else None

    def standards(self, name: str) -> dict[str, Any] | None:
        entry = self.data["standards"].get(name)
        return entry if entry and entry.get("origin") else None

    def run(self, rkey: str) -> dict[str, Any] | None:
        run = self.data["targeted_runs"].get(rkey)
        return run if run and run.get("origin") else None

    def analysis_type(self, run: dict[str, Any], analysis: dict[str, Any] | None) -> str:
        overrides = [o for o in ((analysis or {}).get("type_override"), run.get("type_override")) if o]
        if overrides:
            return max(overrides, key=_order)["type"]
        return "custom" if run.get("custom") else "standard"

    def targeted_rows(self, rkey: str) -> list[TargetedRow]:
        """Rows of one targeted run (empty unless the run has an origin event).

        A run whose setup failed before its analyses were known gets one
        placeholder row with an empty polarity and atlas.
        """
        run = self.run(rkey)
        if run is None:
            return []
        prefix = rkey + "|"
        analyses = {k: v for k, v in self.data["targeted_analyses"].items() if k.startswith(prefix)}
        listed: dict[str, dict[str, Any]] = {}
        for item in run.get("analyses") or []:
            listed[analysis_key(run["project"], run["rta"], run["tga"], item["polarity"], item["atlas"])] = item
        for key, entry in analyses.items():
            listed.setdefault(key, {"polarity": entry["polarity"], "atlas": entry["atlas"],
                                    "category": entry.get("category", ""),
                                    "chromatography": entry.get("chromatography", "")})
        if not listed:
            listed[f"{rkey}||"] = {"polarity": "", "atlas": "", "category": "", "chromatography": ""}
        rows = []
        for key, item in listed.items():
            entry = analyses.get(key)
            steps = dict(run["steps"])
            if entry:
                steps.update(entry["steps"])
            rows.append(TargetedRow(
                project=run["project"], rta=run["rta"], tga=run["tga"],
                polarity=item["polarity"], atlas=item["atlas"],
                category=(entry or {}).get("category") or item.get("category", ""),
                chromatography=(entry or {}).get("chromatography") or item.get("chromatography", ""),
                type=self.analysis_type(run, entry),
                steps=steps,
                setup_ts=run.get("setup_ts", ""),
            ))
        return rows

    def runs_of_project(self, project: str) -> list[str]:
        return [k for k, run in self.data["targeted_runs"].items()
                if run.get("project") == project and run.get("origin")]

    def standards_of_project(self, project: str) -> list[dict[str, Any]]:
        """Standards runs (with an origin event) whose input lists *project*."""
        return [e for e in self.data["standards"].values()
                if e.get("origin") and project in split_projects(e["meta"].get("project"))]

    def project_has_origin(self, project: str) -> bool:
        return (self.untargeted(project) is not None or bool(self.runs_of_project(project))
                or bool(self.standards_of_project(project)))

    def latest_ts(self, project: str) -> str:
        """Latest event time across a project's untargeted, targeted and standards steps."""
        stamps: list[str] = []
        entry = self.data["untargeted"].get(project)
        if entry:
            stamps += [rec.get("ts", "") for rec in entry["steps"].values()]
        for run in self.data["targeted_runs"].values():
            if run.get("project") == project:
                stamps += [rec.get("ts", "") for rec in run["steps"].values()]
        for analysis in self.data["targeted_analyses"].values():
            if analysis.get("project") == project:
                stamps += [rec.get("ts", "") for rec in analysis["steps"].values()]
        for entry in self.standards_of_project(project):
            stamps += [rec.get("ts", "") for rec in entry["steps"].values()]
        return max(stamps, default="")

    def unit_events(self, unit: str) -> list[tuple[str, str, dict[str, Any]]]:
        """Every step record of *unit* as ``(row label, step, record)``, for ``progress show``.

        The latest reclassification of a run or analysis is listed as step
        ``reclassify -> <type>``.
        """
        out: list[tuple[str, str, dict[str, Any]]] = []
        entry = self.data["untargeted"].get(unit)
        if entry:
            out += [("untargeted", name, rec) for name, rec in entry["steps"].items()]
        targeted = [(f"targeted RTA{run['rta']}/TGA{run['tga']}", run)
                    for run in self.data["targeted_runs"].values() if run.get("project") == unit]
        targeted += [(f"targeted RTA{a['rta']}/TGA{a['tga']} {a['polarity']} {a['atlas']}", a)
                     for a in self.data["targeted_analyses"].values() if a.get("project") == unit]
        for label, item in targeted:
            out += [(label, name, rec) for name, rec in item["steps"].items()]
            if item.get("type_override"):
                out.append((label, f"reclassify -> {item['type_override']['type']}", item["type_override"]))
        entry = self.data["standards"].get(unit)
        if entry:
            out += [("standards", name, rec) for name, rec in entry["steps"].items()]
        out.sort(key=lambda item: _order(item[2]))
        return out
