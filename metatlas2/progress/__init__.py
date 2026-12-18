"""Pipeline progress tracking.

Pipeline stage functions record checkpoints as small immutable event files
(:mod:`metatlas2.progress.events`). ``metatlas2.sh progress sync`` folds new
events into a state file (:mod:`metatlas2.progress.state`) and writes them to
the "Metabolomics_Tracking" Google Sheet (:mod:`metatlas2.progress.sheet`).
See ``docs/progress_tracking.md``.
"""

from metatlas2.progress.events import (  # noqa: F401
    DONE,
    FAILED,
    IN_PROGRESS,
    NA,
    NOT_STARTED,
    record,
    step,
)
