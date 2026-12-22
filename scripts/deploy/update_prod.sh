#!/bin/bash
# Keep the production checkout on origin/main, in step with the metatlas2 image.
#
# Runs every 10 minutes from msdata's scrontab (scripts/deploy/msdata.scrontab) inside the
# production clone (/global/common/software/m2650/metatlas2). It replaces both the old
# "pull :latest every 5 minutes" job and a plain `git pull`:
#
#   1. git fetch origin main. If HEAD is already there, exit quietly (the normal case).
#   2. Pull ghcr.io/biorack/metatlas2:sha-<7-char sha> into shifter. CI (.github/workflows/
#      docker.yml) builds that tag, together with :latest, after each merge to main. If it
#      isn't built yet, exit and try again next run: the wrapper and the host-side code
#      (converter orchestrator, shell scripts) never move ahead of the image.
#   3. Pull :latest, which is what metatlas2.sh and the Jupyter kernels run.
#   4. git merge --ff-only, then log the deployed commit.
#
# Every failure is logged as a line starting "ERROR:", and a wait for the image that lasts
# over 2 hours is reported too: the hourly health check (metatlas2/ingest/health.py) emails both.
#
# Usage: update_prod.sh [--dry_run]
# Env:   METATLAS2_PROD_DIR    (default: the checkout this script is in)
#        METATLAS2_PROD_BRANCH (default: main)
#        METATLAS2_IMAGE_REPO  (default: ghcr.io/biorack/metatlas2)
#        SHIFTERIMG            (default: shifterimg)
#        METATLAS2_FETCH_RETRY_SECONDS (default: 30) wait before retrying a failed git fetch
set -euo pipefail
umask 0027

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROD_DIR="${METATLAS2_PROD_DIR:-$(cd "${SCRIPT_DIR}/../.." && pwd)}"
BRANCH="${METATLAS2_PROD_BRANCH:-main}"
IMAGE_REPO="${METATLAS2_IMAGE_REPO:-ghcr.io/biorack/metatlas2}"
SHIFTERIMG="${SHIFTERIMG:-shifterimg}"
FETCH_RETRY_SECONDS="${METATLAS2_FETCH_RETRY_SECONDS:-30}"
DRY_RUN=false
[[ "${1:-}" == "--dry_run" || "${1:-}" == "--dry-run" ]] && DRY_RUN=true

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
# Any command that fails under `set -e` (git, cd, ...) leaves an ERROR line for the health check.
trap 'log "ERROR: update_prod.sh stopped: \"${BASH_COMMAND}\" failed (exit $?, line ${LINENO})."' ERR

# _pull IMAGE -> success if shifter has IMAGE ready (shifterimg can exit 0 on FAILURE).
_pull() {
    local out
    out="$("${SHIFTERIMG}" pull "docker:$1" 2>&1)" || { printf '%s\n' "${out}" | tail -n 3 >&2; return 1; }
    if grep -q "status: FAILURE" <<< "${out}"; then
        printf '%s\n' "${out}" | tail -n 3 >&2
        return 1
    fi
}

cd "${PROD_DIR}"
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
    log "ERROR: ${PROD_DIR} has local changes; production must be a clean clone. Not updating."
    git status --short --untracked-files=no >&2
    exit 1
fi
current="$(git rev-parse HEAD)"
# One retry, so a brief GitHub or network hiccup doesn't raise an alert.
git fetch --quiet origin "${BRANCH}" 2>/dev/null || { sleep "${FETCH_RETRY_SECONDS}"; git fetch --quiet origin "${BRANCH}"; }
target="$(git rev-parse FETCH_HEAD)"
[[ "${current}" == "${target}" ]] && exit 0

short="${target:0:7}"
if ! git merge-base --is-ancestor "${current}" "${target}"; then
    log "ERROR: origin/${BRANCH} (${short}) is not a fast-forward of ${current:0:7}. Not updating."
    exit 1
fi
if [[ "${DRY_RUN}" == "true" ]]; then
    log "[dry-run] would deploy ${current:0:7} -> ${short} after pulling ${IMAGE_REPO}:sha-${short} and :latest"
    exit 0
fi
if ! _pull "${IMAGE_REPO}:sha-${short}"; then
    log "Image ${IMAGE_REPO}:sha-${short} is not available yet (CI still building?). Will retry."
    exit 0
fi
if ! _pull "${IMAGE_REPO}:latest"; then
    log "ERROR: could not pull ${IMAGE_REPO}:latest. Not updating the checkout."
    exit 1
fi
git merge --ff-only --quiet "${target}"
log "Deployed ${short} ($(git log -1 --format='%s' "${target}")); was ${current:0:7}."
