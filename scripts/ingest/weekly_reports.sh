#!/bin/bash
# Send the weekly ingest and untargeted emails from one scron job (weekly_reports in
# scripts/deploy/msdata.scrontab). Same emails, recipients and arguments as the six separate
# Tuesday jobs it replaces:
#   AWS sync report        jgi, egsb    (scripts/ingest/email_aws_report.sh <subdir> <days>)
#   conversion report      jgi, egsb    (scripts/ingest/email_conversion_report.sh <subdir> <days>)
#   untargeted projects    jgi, eb      (scripts/untargeted/email_untargeted_project_report.sh <days> <dept>)
# A failing report does not stop the others; the exit status is 1 if any failed.
#
# Usage: weekly_reports.sh [days]   (default 7)
set -uo pipefail

days="${1:-7}"
[[ "${days}" =~ ^[1-9][0-9]*$ ]] || { >&2 echo "Usage: $0 [days]"; exit 128; }
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPORTS="${WEEKLY_REPORTS_SCRIPTS_DIR:-$(cd "${SCRIPT_DIR}/.." && pwd)}"

log() { printf '%s %s\n' "$(date '+%b %d %H:%M:%S')" "$*"; }

failed=()
run() {
    log "Running $*"
    if ! "$@"; then
        failed+=("$*")
        log "FAILED: $*"
    fi
}

run "${REPORTS}/ingest/email_aws_report.sh" jgi "${days}"
run "${REPORTS}/ingest/email_aws_report.sh" egsb "${days}"
run "${REPORTS}/ingest/email_conversion_report.sh" jgi "${days}"
run "${REPORTS}/ingest/email_conversion_report.sh" egsb "${days}"
run "${REPORTS}/untargeted/email_untargeted_project_report.sh" "${days}" jgi
run "${REPORTS}/untargeted/email_untargeted_project_report.sh" "${days}" eb

if (( ${#failed[@]} )); then
    log "${#failed[@]} of 6 reports failed: ${failed[*]}"
    exit 1
fi
log "All 6 reports sent"
