#!/bin/bash
# Weekly dump of the legacy meta_atlas MySQL database (nerscdb04), keeping only distinct dumps.
#
# Replaces the inline mysqldump in msdata's scrontab (meta_atlas_db_backup). Same database,
# user, options and file names (meta_atlas.<YYYY-MM-DD>.<HHMMSS>.sql.gz), plus:
#   - --skip-dump-date and gzip -n, so an unchanged database gives a byte-identical file;
#   - a dump identical to the newest kept one is discarded (the DB changes rarely now);
#   - the dump is written to a .partial file and renamed when complete, so a dump killed by
#     the time limit never looks like a backup;
#   - with --prune, retention: the newest KEEP_WEEKLY dumps, plus the newest dump of each of
#     the newest KEEP_MONTHLY months. Without --prune it only logs what it would delete.
#
# Usage: backup_meta_atlas_db.sh [--prune] [--no_dump]
#   --no_dump  skip the dump; only apply (or report) retention.
# Env:   MYSQLDUMP (default /usr/bin/mysqldump), MYSQL_HOST (nerscdb04.nersc.gov),
#        MYSQL_USER (meta_atlas_admin; the password comes from msdata's ~/.my.cnf),
#        MYSQL_DB (meta_atlas), BACKUP_DIR (/global/cfs/cdirs/metatlas/mysql_backups),
#        KEEP_WEEKLY (4), KEEP_MONTHLY (6)
set -uo pipefail
umask 0027

MYSQLDUMP="${MYSQLDUMP:-/usr/bin/mysqldump}"
MYSQL_HOST="${MYSQL_HOST:-nerscdb04.nersc.gov}"
MYSQL_USER="${MYSQL_USER:-meta_atlas_admin}"
MYSQL_DB="${MYSQL_DB:-meta_atlas}"
BACKUP_DIR="${BACKUP_DIR:-/global/cfs/cdirs/metatlas/mysql_backups}"
KEEP_WEEKLY="${KEEP_WEEKLY:-4}"
KEEP_MONTHLY="${KEEP_MONTHLY:-6}"

prune=false
dump=true
for arg in "$@"; do
    case "${arg}" in
        --prune) prune=true ;;
        --no_dump) dump=false ;;
        *) >&2 echo "Usage: $0 [--prune] [--no_dump]"; exit 128 ;;
    esac
done

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
# Kept dumps, newest first.
dumps() {
    find "${BACKUP_DIR}" -maxdepth 1 -type f -printf '%f\n' \
        | grep -E "^${MYSQL_DB}\.[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]{6}\.sql\.gz$" | sort -r
}

if [[ "${dump}" == "true" ]]; then
    name="${MYSQL_DB}.$(date +%F.%H%M%S).sql.gz"
    partial="${BACKUP_DIR}/.${name}.partial"
    trap 'rm -f "${partial}"' EXIT
    if ! "${MYSQLDUMP}" -u "${MYSQL_USER}" -h "${MYSQL_HOST}" "${MYSQL_DB}" --no-tablespaces --skip-dump-date \
            | gzip -n > "${partial}"; then
        log "ERROR: mysqldump of ${MYSQL_DB} failed; no backup written."
        exit 1
    fi
    newest="$(dumps | head -n 1)"
    if [[ -n "${newest}" ]] && cmp -s "${partial}" "${BACKUP_DIR}/${newest}"; then
        rm -f "${partial}"
        log "Database unchanged since ${newest}; discarded the new dump."
    else
        mv "${partial}" "${BACKUP_DIR}/${name}"
        log "Wrote ${name} ($(stat -c %s "${BACKUP_DIR}/${name}") bytes)."
    fi
    trap - EXIT
fi

declare -A keep=() months=()
i=0
while IFS= read -r f; do
    [[ -n "${f}" ]] || continue
    month="${f:${#MYSQL_DB}+1:7}"
    (( i < KEEP_WEEKLY )) && keep["${f}"]=1
    if [[ -z "${months[${month}]:-}" ]] && (( ${#months[@]} < KEEP_MONTHLY )); then
        months["${month}"]=1
        keep["${f}"]=1
    fi
    i=$((i + 1))
done < <(dumps)

n_delete=0
while IFS= read -r f; do
    [[ -n "${f}" && -z "${keep[${f}]:-}" ]] || continue
    n_delete=$((n_delete + 1))
    if [[ "${prune}" == "true" ]]; then
        rm -f -- "${BACKUP_DIR}/${f}" && log "Deleted ${f} (retention)."
    else
        log "Would delete ${f} (retention; run with --prune)."
    fi
done < <(dumps)
log "Retention: ${#keep[@]} dump(s) kept, ${n_delete} $([[ "${prune}" == "true" ]] && echo deleted || echo "to delete")."
