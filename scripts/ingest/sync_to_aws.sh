#!/bin/bash
# Archive raw data (.raw files and */other/*) to S3 Glacier with `aws s3 sync`.
# Ported from metatlas-repo/utils/sync_to_aws.sh. Same source, destination, filters and
# log file. Lines are timestamped like moreutils `ts` ("Nov 23 09:50:04 ..."), which the
# AWS email report parses, without needing `ts` installed.
#
# One `aws s3 sync` runs per project directory (<jgi|egsb>/<project>/), so each lists a single
# S3 prefix: memory stays small (scron allows 4 GB; a single sync of the whole tree ran out),
# and if the job is killed, the projects already synced stay done. Projects run newest first
# (names start with the date), so a sync cut off by its time limit has covered the newest data.
#
# Usage: sync_to_aws.sh <jgi|egsb> [--changed_days N]
#   Without --changed_days: every project directory. Run it weekly.
#   With --changed_days N: only project directories that contain a directory whose ctime is
#     within the last N days. A transfer or conversion creates files by renaming them into
#     place, which updates the directory, so new data is always caught. Run it hourly.
# Env:   AWS_CLI (default: aws), RAW_DATA_DIR, S3_RAW_DATA (default s3://northen-archive/raw_data),
#        AWS_SYNC_LOG_DIR (default /global/cfs/cdirs/m2650/aws_s3_sync_log)

usage() {
  >&2 echo "ERROR: Usage: $0 jgi|egsb [--changed_days N]"
  exit 128
}

[ "$#" -ne 1 ] && [ "$#" -ne 3 ] && usage
sub="$1"
{ [ "$sub" = "jgi" ] || [ "$sub" = "egsb" ]; } || usage
changed_days=""
if [ "$#" -eq 3 ]; then
  [ "$2" = "--changed_days" ] || usage
  { [[ "$3" =~ ^[0-9]+$ ]] && [ "$3" -gt 0 ]; } || usage
  changed_days="$3"
fi

nersc_raw_data="${RAW_DATA_DIR:-/global/cfs/cdirs/metatlas/raw_data}"
s3_raw_data="${S3_RAW_DATA:-s3://northen-archive/raw_data}"
log="${AWS_SYNC_LOG_DIR:-/global/cfs/cdirs/m2650/aws_s3_sync_log}/${sub}.log"
src="${nersc_raw_data}/${sub}"
dest="${s3_raw_data}/${sub}"

_ts() { while IFS= read -r line; do printf '%s %s\n' "$(date '+%b %d %H:%M:%S')" "$line"; done; }

# _sync SRC DEST [extra aws filter args...]
_sync() {
  local from="$1" to="$2"
  shift 2
  "${AWS_CLI:-aws}" s3 sync --storage-class GLACIER \
              --color off \
              --no-progress \
              --exclude '*' \
              --include '*.raw' \
              "$@" \
              "${from}" \
              "${to}"
}

_projects() {
  if [ -z "${changed_days}" ]; then
    find "${src}" -mindepth 1 -maxdepth 1 -type d -printf '%P\n' | sort -r
  else
    # ISO time: GNU find and bfs both accept it (bfs rejects "2 days ago").
    local since
    since="$(date -d "${changed_days} days ago" '+%Y-%m-%dT%H:%M:%S')"
    find "${src}" -mindepth 1 -type d -newerct "${since}" -printf '%P\n' | cut -d/ -f1 | sort -ru
  fi
}

{
  mapfile -t projects < <(_projects)
  if [ -z "${changed_days}" ]; then
    echo "Full sync of ${#projects[@]} project(s)"
  elif [ "${#projects[@]}" -gt 0 ]; then
    echo "Incremental sync of ${#projects[@]} project(s) changed in the last ${changed_days} day(s)"
  fi
  # aws joins each filter to the sync root, so the legacy '*/other/*' at <sub>/ is 'other/*'
  # plus '*/other/*' at <sub>/<project>/.
  for project in "${projects[@]}"; do
    [ -n "${project}" ] || continue
    _sync "${src}/${project}" "${dest}/${project}" --include 'other/*' --include '*/other/*'
  done
} 2>&1 \
| _ts \
| tee -a "${log}"
