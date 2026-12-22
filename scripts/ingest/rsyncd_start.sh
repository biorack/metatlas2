#!/bin/bash
# Start the rsync daemon on dtn04.nersc.gov that receives raw data from metabo-dtn
# (scripts/ingest/file_transfer_sync.sh) and writes it into raw_data/{jgi,egsb}. It reads the
# config next to this script (rsyncd.<hostname>.conf). msdata's crontab on dtn04.nersc.gov
# (scripts/deploy/dtn04.crontab) runs it every 5 minutes to restart the daemon if it isn't running.
#
# If the daemon is already running, the new one can't bind the port and exits;
# that's expected. The daemon re-reads its config on every connection, so config
# edits pulled into the checkout take effect without a restart. Changing the
# config *path* (e.g. moving checkouts) needs the running daemon killed first.

set -euo pipefail

umask 027
machine="$(uname -n)"
script_dir="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
config="${script_dir}/rsyncd.${machine}.conf"
[[ -f "${config}" ]] || { echo "rsyncd config not found: ${config}" >&2; exit 1; }
sg metatlas "rsync --daemon --config ${config} --port=39653"
