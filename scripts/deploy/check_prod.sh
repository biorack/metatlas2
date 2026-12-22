#!/bin/bash
# Check production without changing anything: the deploy, msdata's schedule, ingest, untargeted
# and targeted. Run it as yourself (or msdata) after a merge to main, once update_prod.log shows
# "Deployed <sha>", or whenever something looks wrong. See docs/production_checks.md, which also
# covers the real test runs this script doesn't do.
#
# Every check prints PASS, WARN or FAIL; the exit code is the number of FAILs.
#
# Usage: check_prod.sh [--quick]     --quick: skip the container checks (untargeted, targeted)
# Env:   METATLAS2_PROD_DIR (default /global/common/software/m2650/metatlas2)
set -uo pipefail

PROD="${METATLAS2_PROD_DIR:-/global/common/software/m2650/metatlas2}"
M2650=/global/cfs/cdirs/m2650
IMAGE="ghcr.io/biorack/metatlas2"
WRAPPER="${PROD}/scripts/metatlas2.sh"
export METATLAS_DATA_DIR="${METATLAS_DATA_DIR:-/global/cfs/cdirs/metatlas}"
export METATLAS2_PROGRESS=off  # no check may add events to the progress sheet
QUICK=false
[[ "${1:-}" == "--quick" ]] && QUICK=true

fails=0
pass() { printf '  PASS  %s\n' "$*"; }
warn() { printf '  WARN  %s\n' "$*"; }
fail() { printf '  FAIL  %s\n' "$*"; fails=$((fails + 1)); }
section() { printf '\n== %s\n' "$*"; }
indent() { sed 's/^/        /'; }
git_prod() { git -c safe.directory="${PROD}" -C "${PROD}" "$@"; }

scratch="$(mktemp -d)"
trap 'rm -rf "${scratch}"' EXIT
# Run everything from a folder holding a decoy metatlas2 package: production must never import
# code from the caller's working directory (see PYTHONSAFEPATH in metatlas2.sh).
mkdir -p "${scratch}/metatlas2"
printf 'print("DECOY: imported from the working directory")\nraise SystemExit(3)\n' \
    > "${scratch}/metatlas2/__init__.py"
cd "${scratch}" || exit 1

section "Deployment (${PROD})"
head="$(git_prod rev-parse HEAD 2>/dev/null)"
main="$(git ls-remote https://github.com/biorack/metatlas2.git refs/heads/main 2>/dev/null | cut -f1)"
if [[ -z "${main}" ]]; then
    warn "could not read main from GitHub; the clone is at ${head:0:7}"
elif [[ "${head}" == "${main}" ]]; then
    pass "clone is at GitHub main (${head:0:7}: $(git_prod log -1 --format=%s))"
else
    fail "clone is at ${head:0:7} but main is ${main:0:7}; see ${M2650}/deploy_logs/update_prod.log"
fi
if [[ -z "$(git_prod status --porcelain --untracked-files=no 2>&1)" ]]; then
    pass "clone has no local changes"
else
    fail "clone has local changes (update_prod won't deploy):"; git_prod status --short | indent
fi
tag="$(shifter --image="docker:${IMAGE}:latest" printenv METATLAS2_IMAGE_TAG 2>/dev/null)"
if [[ "${tag}" == "sha-${head:0:7}" ]]; then
    pass "image ${IMAGE}:latest is ${tag}, the clone's commit"
else
    fail "image ${IMAGE}:latest is '${tag}', the clone is at ${head:0:7}"
fi
last="$(grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2} ' "${M2650}/deploy_logs/update_prod.log" 2>/dev/null | tail -n 1)"
case "${last}" in
    *ERROR:*)              fail "last update_prod entry is an error: ${last}" ;;
    *"not available yet"*) warn "update_prod is waiting for an image: ${last}" ;;
    *)                     pass "last update_prod entry: ${last:-none yet}" ;;
esac

section "Scheduled jobs (msdata)"
expected="$(grep -oE '^#SCRON --job-name \S+' "${PROD}/scripts/deploy/msdata.scrontab" | awk '{print $3}' | sort -u)"
running="$(squeue -u msdata -h -o '%j' 2>/dev/null | sort -u)"
missing="$(comm -23 <(echo "${expected}") <(echo "${running}"))"
if [[ -z "${missing}" ]]; then
    pass "all $(echo "${expected}" | wc -l) jobs in msdata.scrontab are scheduled"
else
    fail "not scheduled (reinstall as msdata: scrontab ${PROD}/scripts/deploy/msdata.scrontab):"
    echo "${missing}" | indent
fi

section "Ingest health (transfer, conversion, LIMS sync, S3, untargeted schedule, deploy)"
out="$("${PROD}/scripts/ingest/check_ingest_health.sh" --dry_run --state_dir "${scratch}/health" 2>&1)"
rc=$?
if grep -q DECOY <<< "${out}"; then
    fail "the health check imported code from the working directory"
elif [[ ${rc} -eq 0 ]]; then
    pass "health check: $(tail -n 1 <<< "${out}" | cut -d' ' -f3-)"
else
    fail "health check found problems:"; grep PROBLEM <<< "${out}" | cut -d' ' -f3- | indent
fi

if [[ "${QUICK}" == "true" ]]; then
    printf '\n%s FAIL(s); container checks skipped (--quick).\n' "${fails}"
    exit "${fails}"
fi

section "Untargeted"
out="$("${WRAPPER}" untargeted status --print_recent 3 2>&1)"
if [[ $? -eq 0 ]] && ! grep -q DECOY <<< "${out}"; then
    pass "untargeted status reads LIMS and Google Drive"
elif grep -q "Could not get list of projects from Google Drive" <<< "${out}"; then
    # status reads LIMS first, then needs the Drive remote that only msdata's rclone config has.
    warn "untargeted status read LIMS but can't list Google Drive as $(id -un) (msdata's rclone remote)"
else
    fail "untargeted status failed:"; tail -n 5 <<< "${out}" | indent
fi
# Step 1 only, read-only, logging to stdout (not the production log the health check reads).
out="$("${WRAPPER}" untargeted run --config "${PROD}/configs/untargeted/untargeted_pipeline.yaml" \
    --dry_run --log_to_stdout \
    --skip_steps MZmine_Status,MZmine_Submit,FBMN_Status,EB_Status,FBMN_Submit,FBMN_Download,Zip_and_Upload 2>&1)"
rc=$?
scan="$(grep -oE 'Scanned .*' <<< "${out}" | head -n 1)"
if [[ ${rc} -eq 0 && -n "${scan}" ]] && ! grep -q DECOY <<< "${out}"; then
    pass "Step 1 dry run: ${scan}"
    grep -E 'New projects to add|No new projects' <<< "${out}" | sed -E 's/^.*\| //' | indent
else
    fail "untargeted Step 1 dry run failed (exit ${rc}):"; tail -n 8 <<< "${out}" | indent
fi

section "Targeted"
out="$("${WRAPPER}" get-atlases query --polarity POS 2>&1)"
if [[ $? -eq 0 ]] && grep -q 'Querying atlas metadata' <<< "${out}" && ! grep -q DECOY <<< "${out}"; then
    pass "container starts and reads the main database (get-atlases query)"
else
    fail "get-atlases query failed:"; tail -n 5 <<< "${out}" | indent
fi
# What `submit` writes into its batch script must keep the job on the image's code.
out="$(shifter --image="docker:${IMAGE}:latest" --env=PYTHONPATH=/app --env=PYTHONSAFEPATH=1 \
    /app/.venv/bin/python -c 'from metatlas2.targeted.run_targeted_analysis import SLURM_TEMPLATE as t
print("ok" if "--env=PYTHONSAFEPATH=1" in t and "--env=PYTHONPATH={pythonpath}" in t else "missing")' 2>&1)"
if [[ "${out}" == "ok" ]]; then
    pass "submit's batch script sets PYTHONPATH and PYTHONSAFEPATH"
else
    fail "submit's batch script template: ${out}"
fi

printf '\n%s FAIL(s).\n' "${fails}"
exit "${fails}"
