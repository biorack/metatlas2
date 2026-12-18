"""Record pipeline checkpoints as immutable event files.

Each call to :func:`record` writes one JSON file to
``<progress_dir>/events/YYYY/MM/``. Files are written under a temporary name
and renamed into place, so readers never see a partial file and concurrent
writers (SLURM jobs, Jupyter kernels, scron) need no locking.

Recording never raises: progress tracking must not break a pipeline run. A
failure is logged once per process as a warning (later ones at debug level).
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import socket
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import metatlas2.progress.config as pcfg
import metatlas2.shared_tools.logging_config as lcf

logger = lcf.get_logger("progress.events")

NOT_STARTED = "not-started"
IN_PROGRESS = "in-progress"
DONE = "done"
FAILED = "failed"
NA = "na"
#: Status tokens, shared by events and the sheet. ``not-started`` is never
#: recorded: a step without events is not started.
STATUSES = (NOT_STARTED, IN_PROGRESS, DONE, FAILED, NA)
RECORDABLE_STATUSES = (IN_PROGRESS, DONE, FAILED, NA)

WORKFLOWS = ("untargeted", "targeted", "standards")
EVENT_VERSION = 1
MAX_TEXT = 2000

_warned = False


def _warn(message: str, *args: Any) -> None:
    global _warned
    if _warned:
        logger.debug(message, *args)
    else:
        _warned = True
        logger.warning(message + " (further progress-recording errors are logged at debug level)", *args)


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # pragma: no cover - no passwd entry
        return os.environ.get("USER", "unknown")


def _jsonable(value: Any) -> Any:
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return value.item()
        except Exception:
            pass
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    return value


def _truncate(text: Any) -> str | None:
    if text is None:
        return None
    text = str(text)
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


def ensure_shared_dir(path: Path) -> None:
    """Create *path* (and parents) group-writable and setgid, owned by the shared group."""
    missing = []
    current = path
    while not current.exists():
        missing.append(current)
        current = current.parent
    path.mkdir(parents=True, exist_ok=True)
    gid = None
    try:
        import grp

        gid = grp.getgrnam(pcfg.GROUP).gr_gid
    except Exception:
        pass
    for created in reversed(missing):
        try:
            if gid is not None:
                os.chown(created, -1, gid)
            os.chmod(created, 0o2775)
        except OSError:
            pass


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "w") as fh:
        json.dump(payload, fh, sort_keys=True)
    try:
        os.chmod(tmp, 0o664)
    except OSError:
        pass
    os.replace(tmp, path)


def _once_marker(event: dict[str, Any]) -> Path | None:
    root = pcfg.progress_dir()
    if root is None:
        return None
    identity = json.dumps(
        [event["workflow"], event["unit"], event["step"], event["status"], event["scope"], event["detail"]],
        sort_keys=True,
    )
    return root / "once" / hashlib.sha1(identity.encode()).hexdigest()


def record(
    workflow: str,
    unit: str,
    step: str,
    status: str,
    *,
    detail: Any = None,
    link: str | None = None,
    once: bool = False,
    source: str = "live",
    **scope: Any,
) -> Path | None:
    """Record one checkpoint. Returns the event file, or None if nothing was written.

    Args:
        workflow: ``untargeted``, ``targeted`` or ``standards``.
        unit: Project name (targeted/untargeted) or standards run name.
        step: Step name, e.g. ``curation`` or ``mzmine``.
        status: One of :data:`RECORDABLE_STATUSES`.
        detail: Short free text shown in the sheet's hover note.
        link: URL for the step's results (Drive folder, GNPS2 task...).
        once: Write the event only the first time this exact
            (workflow, unit, step, status, scope, detail) is recorded. For
            checks a pipeline repeats on every run.
        source: ``live`` (pipeline), ``sheet`` or ``cli``.
        scope: Identifying fields such as ``polarity``, ``rta``, ``tga``.
            ``None`` values are dropped.
    """
    try:
        if not pcfg.enabled():
            return None
        if workflow not in WORKFLOWS:
            raise ValueError(f"unknown workflow {workflow!r}")
        if status not in RECORDABLE_STATUSES:
            raise ValueError(f"status must be one of {RECORDABLE_STATUSES}, got {status!r}")
        if not unit:
            raise ValueError("unit is empty")
        now = datetime.now(timezone.utc)
        user = _user()
        event = {
            "v": EVENT_VERSION,
            "ts": now.isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "user": user,
            "host": socket.gethostname(),
            "source": source,
            "workflow": workflow,
            "unit": str(unit),
            "scope": {k: _jsonable(v) for k, v in scope.items() if v is not None},
            "step": step,
            "status": status,
            "detail": _truncate(detail),
            "link": link or None,
        }
        if once:
            marker = _once_marker(event)
            if marker is not None:
                ensure_shared_dir(marker.parent)
                try:
                    fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o664)
                    os.close(fd)
                except FileExistsError:
                    return None
        folder = pcfg.events_dir() / f"{now:%Y}" / f"{now:%m}"
        ensure_shared_dir(folder)
        name = f"{now:%Y%m%dT%H%M%S%f}_{user}_{os.getpid()}_{uuid.uuid4().hex[:8]}.json"
        path = folder / name
        _write_json_atomic(path, event)
        return path
    except Exception as err:
        _warn("Could not record progress event %s/%s/%s=%s: %s", workflow, unit, step, status, err)
        return None


class Step:
    """Context manager that records a step's start and its outcome.

    Records ``in-progress`` on entry. On a normal exit it records
    :attr:`status` (default ``done``); on an exception it records ``failed``
    with the exception and re-raises it. :attr:`detail`, :attr:`link` and
    :attr:`scope` may be changed inside the block and apply to the final event.
    """

    def __init__(self, workflow: str, unit: str, step_name: str, *, detail: Any = None,
                 link: str | None = None, **scope: Any) -> None:
        self.workflow = workflow
        self.unit = unit
        self.step = step_name
        self.detail = detail
        self.link = link
        self.scope: dict[str, Any] = dict(scope)
        self.status: str = DONE
        self.skip_final = False

    def __enter__(self) -> "Step":
        record(self.workflow, self.unit, self.step, IN_PROGRESS, detail=self.detail, **self.scope)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            if not self.skip_final:
                record(self.workflow, self.unit, self.step, self.status,
                       detail=self.detail, link=self.link, **self.scope)
        else:
            message = f"{exc_type.__name__}: {exc}" if str(exc) else exc_type.__name__
            record(self.workflow, self.unit, self.step, FAILED, detail=message, link=self.link, **self.scope)
        return False


def step(workflow: str, unit: str, step_name: str, **kwargs: Any) -> Step:
    """Shorthand for :class:`Step`: ``with progress.step("targeted", project, "summary", ...) as s:``."""
    return Step(workflow, unit, step_name, **kwargs)


def read_event(path: str | os.PathLike) -> dict[str, Any] | None:
    """Load an event file, or None if it is unreadable or not a valid event."""
    try:
        with open(path) as fh:
            event = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(event, dict) or event.get("workflow") not in WORKFLOWS:
        return None
    if event.get("status") not in RECORDABLE_STATUSES or not event.get("unit") or not event.get("step"):
        return None
    event.setdefault("scope", {})
    return event
