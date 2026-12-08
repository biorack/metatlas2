#!/bin/bash
# Upload the metatlas main database (metatlas.duckdb) to Zenodo as a new version.
#
# Run this on NERSC whenever the main database has changed (new compounds,
# atlases, MS/MS refs or a schema change) so that portable-mode users (laptops,
# Dori, other HPC) receive it on their next metatlas2.sh run.
#
# Prerequisites:
#   1. ZENODO_ACCESS_TOKEN set in your environment:
#        export ZENODO_ACCESS_TOKEN="your-personal-access-token"
#      Generate one at https://zenodo.org/account/settings/applications/tokens/new/
#      with scopes deposit:write and deposit:actions.
#   2. METATLAS_DATA_DIR set (already required for the workflow):
#        export METATLAS_DATA_DIR=/global/cfs/cdirs/metatlas
#   3. The concept ID of the existing deposit (stable across versions), read from
#      $METATLAS_DATA_DIR/databases/main_db/.zenodo_concept_id or given as
#      ZENODO_CONCEPT_ID. With neither, a brand-new deposit is created.
#
# On success the script publishes the new version, updates ZENODO_MAIN_DB_DOI in
# scripts/metatlas2.sh, and tells you to commit that change.
#
# Usage:
#   scripts/upload_main_db_to_zenodo.sh
#   ZENODO_CONCEPT_ID=12345 scripts/upload_main_db_to_zenodo.sh

set -euo pipefail

ZENODO_API="https://zenodo.org/api"
DB_FILENAME="metatlas.duckdb"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
METATLAS2_SCRIPT="${SCRIPT_DIR}/metatlas2.sh"

die() { printf '%s\n' "$@" >&2; exit 1; }

[[ -n "${ZENODO_ACCESS_TOKEN:-}" ]] || die \
    "Error: ZENODO_ACCESS_TOKEN is not set." \
    "Generate a token at https://zenodo.org/account/settings/applications/tokens/new/" \
    "then: export ZENODO_ACCESS_TOKEN=your-token"
[[ -n "${METATLAS_DATA_DIR:-}" ]] || die "Error: METATLAS_DATA_DIR is not set."

DB_PATH="${METATLAS_DATA_DIR}/databases/main_db/${DB_FILENAME}"
CONCEPT_ID_FILE="${METATLAS_DATA_DIR}/databases/main_db/.zenodo_concept_id"
[[ -f "${DB_PATH}" ]] || die "Error: Database file not found: ${DB_PATH}"

# zenodo METHOD URL [CURL_ARGS...] -> response body on stdout.
# Follows redirects (Zenodo answers a concept ID with a 302 to the latest
# record) and stops with Zenodo's own error message on any non-2xx status.
zenodo() {
    local method="$1" url="$2" out status body; shift 2
    out="$(curl -sSL -X "${method}" \
        -H "Authorization: Bearer ${ZENODO_ACCESS_TOKEN}" \
        -w $'\n%{http_code}' "$@" "${url}")" || die "Error: request failed: ${method} ${url}"
    status="${out##*$'\n'}"
    body="${out%$'\n'*}"
    if [[ "${status}" != 2* ]]; then
        die "Error: Zenodo returned HTTP ${status} for ${method} ${url}" "${body}"
    fi
    printf '%s' "${body}"
}

# json_get EXPR -> evaluate a Python expression on the JSON document 'd' read from stdin.
json_get() {
    python3 -c "import json, sys; d = json.load(sys.stdin); print($1)"
}

# ---------------------------------------------------------------------------
# Resolve the concept record ID (stable across versions)
# ---------------------------------------------------------------------------
if [[ -n "${ZENODO_CONCEPT_ID:-}" ]]; then
    CONCEPT_ID="${ZENODO_CONCEPT_ID}"
elif [[ -f "${CONCEPT_ID_FILE}" ]]; then
    CONCEPT_ID="$(tr -d '[:space:]' < "${CONCEPT_ID_FILE}")"
    echo "Using concept ID from ${CONCEPT_ID_FILE}: ${CONCEPT_ID}"
else
    CONCEPT_ID=""
fi

# ---------------------------------------------------------------------------
# Create a draft: a new version of the existing deposit, or a new deposit
# ---------------------------------------------------------------------------
if [[ -n "${CONCEPT_ID}" ]]; then
    echo "Creating new version of Zenodo deposit (concept ID: ${CONCEPT_ID})..."

    LATEST_ID="$(zenodo GET "${ZENODO_API}/records/${CONCEPT_ID}" | json_get "d['id']")"
    echo "  Latest published record ID: ${LATEST_ID}"

    # newversion returns the published record; the draft is in links.latest_draft.
    # If a draft already exists (e.g. from an interrupted run) Zenodo returns it.
    DRAFT_URL="$(zenodo POST "${ZENODO_API}/deposit/depositions/${LATEST_ID}/actions/newversion" \
        | json_get "d['links']['latest_draft']")"
    DEPOSIT_ID="$(basename "${DRAFT_URL}")"
    echo "  Draft deposit ID: ${DEPOSIT_ID}"

    # Drafts inherit the previous version's files: remove them before uploading.
    for file_id in $(zenodo GET "${ZENODO_API}/deposit/depositions/${DEPOSIT_ID}/files" \
            | json_get "' '.join(f['id'] for f in d)"); do
        zenodo DELETE "${ZENODO_API}/deposit/depositions/${DEPOSIT_ID}/files/${file_id}" >/dev/null
    done
else
    echo "Creating new Zenodo deposit..."
    METADATA="$(python3 -c "
import json, datetime
print(json.dumps({'metadata': {
    'title': 'Metatlas2 Main Database',
    'upload_type': 'dataset',
    'description': (
        'The metatlas2 main DuckDB database containing compounds, atlases, MS/MS '
        'references and the project registry for the metatlas2 targeted metabolomics '
        'workflow. Downloaded automatically by metatlas2.sh when running outside NERSC.'
    ),
    'creators': [{'name': 'Metatlas2 Team', 'affiliation': 'Lawrence Berkeley National Laboratory'}],
    'access_right': 'open',
    'license': 'cc-by-4.0',
    'keywords': ['metabolomics', 'metatlas', 'database', 'targeted analysis'],
    'version': datetime.date.today().strftime('v%Y%m%d'),
}}))
")"
    DEPOSIT_ID="$(zenodo POST "${ZENODO_API}/deposit/depositions" \
        -H "Content-Type: application/json" -d "${METADATA}" | json_get "d['id']")"
    echo "  New deposit ID: ${DEPOSIT_ID}"
fi

# ---------------------------------------------------------------------------
# Upload via the bucket API (the legacy /files endpoint rejects files > ~100 MB)
# ---------------------------------------------------------------------------
BUCKET_URL="$(zenodo GET "${ZENODO_API}/deposit/depositions/${DEPOSIT_ID}" | json_get "d['links']['bucket']")"
echo "Uploading ${DB_FILENAME} ($(du -sh "${DB_PATH}" | cut -f1)) to deposit ${DEPOSIT_ID}..."
UPLOAD_KEY="$(zenodo PUT "${BUCKET_URL}/${DB_FILENAME}" \
    -H "Content-Type: application/octet-stream" --upload-file "${DB_PATH}" | json_get "d['key']")"
echo "  Upload complete (key: ${UPLOAD_KEY})"

# ---------------------------------------------------------------------------
# Publish
# ---------------------------------------------------------------------------
echo "Publishing deposit ${DEPOSIT_ID}..."
PUBLISH_RESPONSE="$(zenodo POST "${ZENODO_API}/deposit/depositions/${DEPOSIT_ID}/actions/publish")"
NEW_DOI="$(printf '%s' "${PUBLISH_RESPONSE}" | json_get "d['doi']")"
NEW_CONCEPT_ID="$(printf '%s' "${PUBLISH_RESPONSE}" | json_get "d['conceptrecid']")"
echo "${NEW_CONCEPT_ID}" > "${CONCEPT_ID_FILE}"

DOI_URL="https://doi.org/${NEW_DOI}"
DOI_PATTERN='^ZENODO_MAIN_DB_DOI="[^"]*"'
if grep -qE "${DOI_PATTERN}" "${METATLAS2_SCRIPT}"; then
    sed -i -E "s|${DOI_PATTERN}|ZENODO_MAIN_DB_DOI=\"${DOI_URL}\"|" "${METATLAS2_SCRIPT}"
    DOI_MSG="Updated ZENODO_MAIN_DB_DOI in ${METATLAS2_SCRIPT}."
else
    DOI_MSG="Could not find ZENODO_MAIN_DB_DOI in ${METATLAS2_SCRIPT}: set it to \"${DOI_URL}\" by hand."
fi

echo ""
echo "=========================================="
echo "Upload complete!"
echo "=========================================="
echo "  New DOI:    ${DOI_URL}"
echo "  Concept ID: ${NEW_CONCEPT_ID}  (saved to ${CONCEPT_ID_FILE})"
echo ""
echo "${DOI_MSG}"
echo "Commit and push that change so portable-mode users download the new"
echo "database on their next metatlas2.sh run."
echo "=========================================="
