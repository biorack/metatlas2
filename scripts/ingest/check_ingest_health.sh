#!/bin/bash
# Hourly ingest health check: email when a scheduled job stops running or its scron log
# shows failures (Permission denied, time limit, out of memory). Logic and thresholds are in
# metatlas2/ingest/health.py; see docs/raw_data_ingest.md (Health check).
#
# Runs on the host with plain python3.11 (standard library only) from this checkout, like
# convert-raw. If the check itself crashes, its output is emailed, so a broken checker
# can't fail silently.
#
# Usage: check_ingest_health.sh [--dry_run] [--max_age_hours H] [--state_dir DIR] ...
# Env:   METATLAS2_HOST_PYTHON (default /usr/bin/python3.11)
#        HEALTH_RECIPIENTS_FILE (default /global/cfs/cdirs/metatlas/raw_data/email_untargeted_errors-warnings)
#        METATLAS2_REPORT_SENDER  optional mailx -R reply-to address
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
HOST_PY="${METATLAS2_HOST_PYTHON:-/usr/bin/python3.11}"
export HEALTH_RECIPIENTS_FILE="${HEALTH_RECIPIENTS_FILE:-/global/cfs/cdirs/metatlas/raw_data/email_untargeted_errors-warnings}"

# PYTHONSAFEPATH: import from this checkout only, never from the caller's working directory.
output="$(PYTHONPATH="${REPO_DIR}" PYTHONSAFEPATH=1 "${HOST_PY}" -m metatlas2.ingest.health "$@" 2>&1)"
rc=$?
while IFS= read -r line; do printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "${line}"; done <<< "${output}"

if [[ ${rc} -ne 0 ]] && ! [[ " $* " == *" --dry_run "* || " $* " == *" --dry-run "* ]]; then
    sender_args=()
    [[ -n "${METATLAS2_REPORT_SENDER:-}" ]] && sender_args=(-R "${METATLAS2_REPORT_SENDER}")
    addresses="$(grep -v '^[[:space:]]*#' "${HEALTH_RECIPIENTS_FILE}" 2>/dev/null | tr '\n' ' ')"
    if [[ -n "${addresses// }" ]]; then
        # shellcheck disable=SC2086
        printf 'The metatlas2 ingest health check failed to run (exit %s) on %s:\n\n%s\n' \
            "${rc}" "$(uname -n)" "${output}" \
            | mailx -S sendwait -s "metatlas2 ingest health check FAILED to run" "${sender_args[@]}" ${addresses}
    fi
fi
exit "${rc}"
