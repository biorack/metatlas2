#!/bin/bash
# Host-side wrapper: runs metatlas2 repo commands inside a container.
# Supports Shifter (NERSC), Docker (laptops, workstations) and Apptainer/Singularity
# (Dori and other HPC systems), detected automatically via PATH lookup.
#
# Usage:
#   metatlas2.sh [--image TAG] [--dev] run    --config FILE --project NAME [--rt-align-num N] [--analysis-num N] ...
#   metatlas2.sh [--image TAG] [--dev] submit --config FILE --project NAME [--rt-align-num N] [--analysis-num N] ...  (NERSC only)
#   metatlas2.sh [--port PORT] jupyter                                    (Docker / Apptainer only)
#   metatlas2.sh [--image TAG] [--dev] add-compounds --input_csv FILE [--overwrite_db]
#   metatlas2.sh [--image TAG] [--dev] add-atlases --config_path FILE [--custom]
#   metatlas2.sh [--image TAG] [--dev] add-msms-refs --config_path FILE
#   metatlas2.sh [--image TAG] [--dev] standards-annotation --config_path FILE [--no-default-tag]
#   metatlas2.sh [--image TAG] [--dev] get-atlases fetch --atlas_uids UID1,UID2 [--output_path PATH] [--database_path PATH]
#   metatlas2.sh [--image TAG] [--dev] get-atlases query [--chromatography X] [--polarity X] [--atlas_category X] [--atlas_name X] [--created_by X] [--database_path PATH]
#   metatlas2.sh [--image TAG] [--dev] get-db-table --table-name NAME [--output_path PATH] [--database_path PATH]
#   metatlas2.sh [--image TAG] [--dev] update-tags {add|remove|retag} --input-csv FILE   (NERSC only)
#   metatlas2.sh [--image TAG] [--dev] update-tags retrieve                              (NERSC only)
#   metatlas2.sh [--image TAG] [--dev] convert-raw convert {jgi|egsb} [--dry_run] [--max_workers N] ...  (NERSC only)
#   metatlas2.sh [--image TAG] [--dev] convert-raw convert-file PATH.raw                 (NERSC only)
#   metatlas2.sh [--image TAG] [--dev] lims-sync [--dry_run] [--skip_file_tables] ...
#   metatlas2.sh [--image TAG] [--dev] untargeted run [--config FILE] [--dry_run] [--direct_input P1,P2] ...
#   metatlas2.sh [--image TAG] [--dev] untargeted status [--print_recent N] [--direct_input P1,P2]
#   metatlas2.sh [--image TAG] [--dev] untargeted mirror-raw --mode {hard|soft} --direct_input P1,P2
#   metatlas2.sh [--image TAG] [--dev] untargeted write-config FILE
#   metatlas2.sh [--image TAG] [--dev] progress sync [--dry-run] [--all]                 (NERSC only)
#   metatlas2.sh [--image TAG] [--dev] progress setup-sheet [--spreadsheet-id ID]        (NERSC only)
#   metatlas2.sh [--image TAG] [--dev] progress set-type {custom|standard} --project P --rta N --tga M [--polarity X --atlas Y]  (NERSC only)
#   metatlas2.sh [--image TAG] [--dev] progress show UNIT                                (NERSC only)
#   metatlas2.sh [--image TAG] --sandbox                                   (Docker only)
#
#   Wrapper flags (--image, --dev, --sandbox, --skip-db-update, --port) may appear
#   anywhere on the command line; they are removed before the rest is forwarded.
#
#   Portable mode (Docker / Apptainer): FILE (run/untargeted --config, --config_path,
#   --input_csv, untargeted write-config) is a file name in $METATLAS_DATA_DIR/configs
#   (or a path relative to it), not a path. On NERSC, FILE is an ordinary path.
#
# Flags (consumed by this script, not forwarded to Python):
#   --image TAG   Use a specific image tag instead of the default (latest).
#                 Overrides the METATLAS2_IMAGE_TAG environment variable.
#                 In portable mode only allowed with --sandbox.
#   --dev         Mount the local repository source over the installed package,
#                 so edits to the working tree take effect immediately.
#   --sandbox     Developer sandbox (Docker only): download the sandbox data package
#                 to ~/.metatlas2-sandbox/, wipe its DB and outputs, and open
#                 JupyterLab with the sandbox workflow notebook and the local repo
#                 mounted (implies --dev). Refuses to start on 'main' or a
#                 detached HEAD; create a feature branch first.
#   --skip-db-update
#                 Portable mode only: do not download the main DB from Zenodo, even
#                 if a newer version is published (keeps local add-atlases changes).
#   --port PORT   JupyterLab port for the 'jupyter' subcommand (default: 8889).
#                 Can also be set via METATLAS2_JUPYTER_PORT env var.
#
# Runtime detection (automatic; override with METATLAS2_RUNTIME=shifter|docker|apptainer):
#   1. 'shifter' on PATH   -> Shifter (NERSC/Perlmutter)
#   2. 'docker' on PATH    -> Docker (portable mode)
#   3. 'apptainer' or 'singularity' on PATH -> Apptainer (portable mode, e.g. Dori)
#
# Portable mode (Docker or Apptainer, i.e. off NERSC):
#   - Your own .h5 files and config under $METATLAS_DATA_DIR, always on the
#     'latest' image. On first run (or when ZENODO_MAIN_DB_DOI changes) the main
#     DuckDB is downloaded from Zenodo into
#     $METATLAS_DATA_DIR/databases/main_db/metatlas.duckdb (see --skip-db-update).
#     Atlas 'tags' are not supported; use add-atlases + 'uid'.
#   - Apptainer keeps a converted copy of the image in
#     $METATLAS_DATA_DIR/.apptainer/ and refreshes it when 'latest' changes.
#   - sandbox (--sandbox, Docker only): see above. The sandbox data package is
#     published with sandbox/prepare_sandbox_data_package.sh (on NERSC), which
#     updates ZENODO_SANDBOX_DATA_DOI below.
#   To publish a new main DB version, run scripts/upload_main_db_to_zenodo.sh on
#   NERSC; it updates ZENODO_MAIN_DB_DOI below.
#
# Note: keep this script compatible with bash 3.2 (the macOS /bin/bash). In
# particular, expand arrays that may be empty as ${ARR[@]+"${ARR[@]}"}, because
# bash < 4.4 treats an empty array as unbound under 'set -u'.

set -euo pipefail

ZENODO_MAIN_DB_DOI="https://doi.org/10.5281/zenodo.25507140"
ZENODO_SANDBOX_DATA_DOI="https://doi.org/10.5281/zenodo.24517305"

IMAGE_REPO="ghcr.io/biorack/metatlas2"
IMAGE_TAG="${METATLAS2_IMAGE_TAG:-latest}"
DEV_MODE=false
SANDBOX_MODE=false
SKIP_DB_UPDATE=false
JUPYTER_DEFAULT_URL=""
JUPYTER_PORT="${METATLAS2_JUPYTER_PORT:-8889}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PASSTHROUGH_ARGS=()
SUB_ARGS=()

# ---------------------------------------------------------------------------
# Helpers (defined once, shared by every runtime / subcommand)
# ---------------------------------------------------------------------------
die() { printf '%s\n' "$@" >&2; exit 1; }

usage() { sed -n '2,/^set -euo pipefail/p' "${BASH_SOURCE[0]}" | sed '$d' | sed -E 's/^# ?//'; }

# _parse_arg --key ARGS...  -> value of "--key VAL" or "--key=VAL" (empty if absent)
_parse_arg() {
    local key="$1" val=""; shift
    while [[ $# -gt 0 ]]; do
        case "$1" in
            "${key}="*) val="${1#*=}"; break ;;
            "${key}")   val="${2:-}"; break ;;
        esac
        shift
    done
    echo "${val}"
}

# _has_flag --flag ARGS...  -> success if the flag is present
_has_flag() {
    local flag="$1" arg; shift
    for arg in "$@"; do [[ "${arg}" == "${flag}" ]] && return 0; done
    return 1
}

# _py_str VAL -> Python literal: None if VAL is empty, else 'VAL'
_py_str() { if [[ -n "$1" ]]; then echo "'$1'"; else echo "None"; fi; }

# _stamp_stale STAMP_FILE VALUE -> success if stamp is missing or differs from VALUE
_stamp_stale() {
    [[ ! -f "$1" ]] || [[ "$(cat "$1" 2>/dev/null || echo unknown)" != "$2" ]]
}

# _set_sub_args -> SUB_ARGS = PASSTHROUGH_ARGS without the subcommand (bash 3.2 safe)
_set_sub_args() {
    SUB_ARGS=()
    if [[ -n "${PASSTHROUGH_ARGS[1]+set}" ]]; then
        SUB_ARGS=("${PASSTHROUGH_ARGS[@]:1}")
    fi
}

# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------
while [[ $# -gt 0 ]]; do
    case "$1" in
        --image)        [[ $# -ge 2 ]] || die "Error: --image needs a tag."; IMAGE_TAG="$2"; shift 2 ;;
        --image=*)      IMAGE_TAG="${1#*=}"; shift ;;
        --dev)          DEV_MODE=true; shift ;;
        --sandbox)      SANDBOX_MODE=true; shift ;;
        --skip-db-update) SKIP_DB_UPDATE=true; shift ;;
        --port)         [[ $# -ge 2 ]] || die "Error: --port needs a number."; JUPYTER_PORT="$2"; shift 2 ;;
        --port=*)       JUPYTER_PORT="${1#*=}"; shift ;;
        *)              PASSTHROUGH_ARGS+=("$1"); shift ;;
    esac
done

SUBCOMMAND="${PASSTHROUGH_ARGS[0]:-}"
_set_sub_args
IMAGE_FULL="${IMAGE_REPO}:${IMAGE_TAG}"
MODE="prod"; [[ "${DEV_MODE}" == "true" ]] && MODE="dev"

if [[ "${SANDBOX_MODE}" != "true" ]]; then
    case "${SUBCOMMAND}" in
        ""|-h|--help|help) usage; exit 0 ;;
    esac
fi

# ---------------------------------------------------------------------------
# Runtime detection: shifter (NERSC), then docker, then apptainer/singularity.
# ---------------------------------------------------------------------------
APPTAINER_BIN=""
if [[ -n "${METATLAS2_RUNTIME:-}" ]]; then
    RUNTIME="${METATLAS2_RUNTIME}"
    case "${RUNTIME}" in
        shifter|docker) command -v "${RUNTIME}" &>/dev/null || die "Error: METATLAS2_RUNTIME=${RUNTIME}, but '${RUNTIME}' is not on PATH." ;;
        apptainer|singularity) RUNTIME="apptainer" ;;
        *) die "Error: METATLAS2_RUNTIME must be shifter, docker or apptainer (got '${RUNTIME}')." ;;
    esac
elif command -v shifter &>/dev/null; then
    RUNTIME="shifter"
elif command -v docker &>/dev/null; then
    RUNTIME="docker"
elif command -v apptainer &>/dev/null || command -v singularity &>/dev/null; then
    RUNTIME="apptainer"
else
    die "Error: no container runtime found (looked for shifter, docker, apptainer, singularity)." \
        "On a laptop, install Docker (https://docs.docker.com/get-docker/)." \
        "On an HPC system, ask its administrators whether Apptainer is available."
fi
if [[ "${RUNTIME}" == "apptainer" ]]; then
    APPTAINER_BIN="$(command -v apptainer || command -v singularity || true)"
    [[ -n "${APPTAINER_BIN}" ]] || die "Error: METATLAS2_RUNTIME=apptainer, but neither 'apptainer' nor 'singularity' is on PATH."
fi
PORTABLE=true; [[ "${RUNTIME}" == "shifter" ]] && PORTABLE=false

# ---------------------------------------------------------------------------
# Portable image policy and sandbox setup
# ---------------------------------------------------------------------------
if [[ "${PORTABLE}" == "true" && "${SANDBOX_MODE}" != "true" && "${IMAGE_TAG}" != "latest" ]]; then
    die "Error: --image is only supported with --sandbox off NERSC." \
        "Local (non-NERSC) runs always use the latest image."
fi

if [[ "${SANDBOX_MODE}" == "true" ]]; then
    [[ "${RUNTIME}" == "docker" ]] || die \
        "Error: --sandbox requires Docker (it is for developing on your own machine)." \
        "On NERSC, use the 'metatlas2 (dev - local repo)' kernel instead."
    [[ -z "${SUBCOMMAND}" ]] || die "Error: --sandbox does not take a subcommand (got '${SUBCOMMAND}')."

    # Edits must happen on a feature branch so they can become a PR.
    BRANCH="$(git -C "${REPO_DIR}" symbolic-ref --short -q HEAD || true)"
    if [[ -z "${BRANCH}" || "${BRANCH}" == "main" ]]; then
        die "Error: the sandbox runs your local clone (${REPO_DIR}), which is on '${BRANCH:-a detached HEAD}'." \
            "Create a feature branch before editing code, then re-run:" \
            "    git -C '${REPO_DIR}' switch -c <your-branch-name>"
    fi

    SANDBOX_DIR="${HOME}/.metatlas2-sandbox"
    SANDBOX_STAMP="${SANDBOX_DIR}/.zenodo_version"
    echo "=========================================="
    echo "Metatlas2 sandbox"
    echo "=========================================="
    echo "Repo:    ${REPO_DIR} (branch '${BRANCH}', mounted read-only)"
    echo "Data:    ${SANDBOX_DIR}"
    echo "Image:   ${IMAGE_FULL}"
    echo "Package: ${ZENODO_SANDBOX_DATA_DOI}"
    echo "         If your change affects the sandbox h5 data, publish a new package first:"
    echo "         sandbox/prepare_sandbox_data_package.sh (on NERSC)."
    echo ""

    # Continue as 'metatlas2.sh --dev jupyter' on the sandbox data dir. The
    # package download and reset happen below, once the image is available.
    export METATLAS_DATA_DIR="${SANDBOX_DIR}"
    DEV_MODE=true
    MODE="dev"
    SUBCOMMAND="jupyter"
    PASSTHROUGH_ARGS=("jupyter")
    SUB_ARGS=()
    JUPYTER_DEFAULT_URL="/lab/tree/sandbox_workflow.ipynb"
fi

# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
[[ -n "${METATLAS_DATA_DIR:-}" ]] || die \
    "Error: METATLAS_DATA_DIR is not set." \
    "Add 'export METATLAS_DATA_DIR=/path/to/data' to ~/.bashrc (or ~/.zshrc on macOS) and re-source it."
METATLAS_DATA_DIR="${METATLAS_DATA_DIR%/}"
if [[ "${PORTABLE}" == "true" && ! -d "${METATLAS_DATA_DIR}" ]]; then
    mkdir -p "${METATLAS_DATA_DIR}" || die "Error: cannot create METATLAS_DATA_DIR (${METATLAS_DATA_DIR})."
fi

if [[ "${SUBCOMMAND}" == "jupyter" && "${RUNTIME}" == "shifter" ]]; then
    die "Error: 'jupyter' is only supported off NERSC (Docker or Apptainer)." \
        "On NERSC, use JupyterHub directly to open curation notebooks."
fi
if [[ "${SUBCOMMAND}" == "submit" && "${PORTABLE}" == "true" ]]; then
    die "Error: 'submit' is only supported on NERSC." \
        "On Dori or another Slurm cluster, put 'metatlas2.sh run ...' in your own sbatch script" \
        "(see docs/portable_hpc.md)."
fi
if [[ "${SUBCOMMAND}" == "update-tags" && "${PORTABLE}" == "true" ]]; then
    die "Error: 'update-tags' edits the centralized atlas sheet, which is only available on NERSC."
fi
if [[ "${SUBCOMMAND}" == "progress" && "${PORTABLE}" == "true" ]]; then
    die "Error: 'progress' reads the NERSC progress events and writes the Metabolomics Tracking sheet;" \
        "it is only available on NERSC (see docs/progress_tracking.md)."
fi

# Dev mode prepends the repo to PYTHONPATH
PYTHONPATH_VALUE="/app"
[[ "${DEV_MODE}" == "true" ]] && PYTHONPATH_VALUE="${REPO_DIR}:/app"

# ---------------------------------------------------------------------------
# Portable mode only: input files given on the command line (configs, CSVs) must
# be in $METATLAS_DATA_DIR/configs and are passed by name (or by a path relative
# to that folder). The container sees only $METATLAS_DATA_DIR, so the name is
# rewritten to the absolute path, which is the same inside and outside.
# ---------------------------------------------------------------------------
if [[ "${PORTABLE}" == "true" ]]; then
    CONFIG_DIR="${METATLAS_DATA_DIR}/configs"
    CONFIG_FLAG="" CONFIG_MUST_EXIST=true
    case "${SUBCOMMAND}" in
        run)                                             CONFIG_FLAG="--config" ;;
        standards-annotation|add-atlases|add-msms-refs)  CONFIG_FLAG="--config_path" ;;
        add-compounds)                                   CONFIG_FLAG="--input_csv" ;;
        untargeted)
            if [[ "${SUB_ARGS[0]:-}" == "write-config" ]]; then
                CONFIG_FLAG="write-config"; CONFIG_MUST_EXIST=false   # positional output file
            else
                CONFIG_FLAG="--config"
            fi
            ;;
    esac

    if [[ -n "${CONFIG_FLAG}" ]]; then
        i=0
        while [[ ${i} -lt ${#PASSTHROUGH_ARGS[@]} ]]; do
            arg="${PASSTHROUGH_ARGS[$i]}"
            CONFIG_IDX=""
            if [[ ${i} -gt 0 && "${arg}" == "${CONFIG_FLAG}" ]]; then
                CONFIG_IDX=$((i+1)); CONFIG_NAME="${PASSTHROUGH_ARGS[$CONFIG_IDX]:-}"; CONFIG_PREFIX=""
            elif [[ ${i} -gt 0 && "${arg}" == "${CONFIG_FLAG}="* ]]; then
                CONFIG_IDX=${i}; CONFIG_NAME="${arg#*=}"; CONFIG_PREFIX="${CONFIG_FLAG}="
            fi
            i=$((i+1))
            [[ -n "${CONFIG_IDX}" ]] || continue

            [[ -n "${CONFIG_NAME}" ]] || die "Error: ${CONFIG_FLAG} needs a file name."
            if [[ "${CONFIG_NAME}" == /* || "/${CONFIG_NAME}/" == */../* ]]; then
                die "Error: off NERSC, ${CONFIG_FLAG} takes a file name in \$METATLAS_DATA_DIR/configs, not a path (got '${CONFIG_NAME}')." \
                    "Move the file to ${CONFIG_DIR}/ and pass only its name, e.g. ${CONFIG_FLAG} $(basename "${CONFIG_NAME}")"
            fi
            CONFIG_ABS="${CONFIG_DIR}/${CONFIG_NAME}"
            if [[ "${CONFIG_MUST_EXIST}" == "true" ]]; then
                [[ -f "${CONFIG_ABS}" ]] || die "Error: ${CONFIG_ABS} not found." \
                    "Off NERSC, put the file in ${CONFIG_DIR}/ and pass only its name to ${CONFIG_FLAG}."
            else
                mkdir -p "$(dirname "${CONFIG_ABS}")"
            fi
            PASSTHROUGH_ARGS[CONFIG_IDX]="${CONFIG_PREFIX}${CONFIG_ABS}"
            break
        done
        _set_sub_args
    fi
fi

# ---------------------------------------------------------------------------
# Apptainer: keep a converted copy of the image (SIF) in the data dir and
# refresh it when the registry's copy of the tag changes.
# ---------------------------------------------------------------------------
# _registry_digest -> digest of IMAGE_FULL in the registry (fails if offline)
_registry_digest() {
    local token
    token="$(curl -fsS --max-time 20 "https://ghcr.io/token?scope=repository:${IMAGE_REPO#ghcr.io/}:pull" \
        | sed -E 's/.*"token" *: *"([^"]+)".*/\1/')" || return 1
    [[ -n "${token}" ]] || return 1
    curl -fsSI --max-time 20 \
        -H "Authorization: Bearer ${token}" \
        -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json" \
        "https://ghcr.io/v2/${IMAGE_REPO#ghcr.io/}/manifests/${IMAGE_TAG}" \
        | tr -d '\r' | awk 'tolower($1) == "docker-content-digest:" { print $2 }'
}

_prepare_apptainer_image() {
    local sif_dir="${METATLAS_DATA_DIR}/.apptainer"
    SIF_PATH="${sif_dir}/metatlas2_${IMAGE_TAG}.sif"
    local stamp="${SIF_PATH}.digest" digest="" tmp
    mkdir -p "${sif_dir}"
    # Keep Apptainer's layer cache out of $HOME, which is often small on HPC systems.
    export APPTAINER_CACHEDIR="${APPTAINER_CACHEDIR:-${sif_dir}/cache}"
    export SINGULARITY_CACHEDIR="${SINGULARITY_CACHEDIR:-${APPTAINER_CACHEDIR}}"

    digest="$(_registry_digest 2>/dev/null || true)"
    if [[ -z "${digest}" ]]; then
        if [[ -f "${SIF_PATH}" ]]; then
            echo "Warning: could not check ${IMAGE_FULL} in the registry (offline?); using ${SIF_PATH}." >&2
            return 0
        fi
        echo "Warning: could not read the registry digest of ${IMAGE_FULL}; pulling by tag." >&2
    elif [[ -f "${SIF_PATH}" ]] && ! _stamp_stale "${stamp}" "${digest}"; then
        return 0
    fi

    echo "Converting ${IMAGE_FULL} to an Apptainer image (first run or new image; this takes a few minutes)..."
    tmp="${SIF_PATH}.tmp.$$"
    # shellcheck disable=SC2064
    trap "rm -f '${tmp}'" EXIT
    local ref="docker://${IMAGE_FULL}"
    [[ -z "${digest}" ]] || ref="docker://${IMAGE_REPO}@${digest}"
    if ! "${APPTAINER_BIN}" pull --force "${tmp}" "${ref}" >&2; then
        [[ -f "${SIF_PATH}" ]] || die "Error: could not pull ${IMAGE_FULL} and no local copy exists."
        echo "Warning: could not pull ${IMAGE_FULL}; using ${SIF_PATH}." >&2
        rm -f "${tmp}"
        return 0
    fi
    mv -f "${tmp}" "${SIF_PATH}"
    trap - EXIT
    if [[ -n "${digest}" ]]; then echo "${digest}" > "${stamp}"; else rm -f "${stamp}"; fi
    echo "Apptainer image ready: ${SIF_PATH}"
}

# _ctr_env NAME VALUE -> pass NAME=VALUE into Apptainer containers. Apptainer
# forwards APPTAINERENV_* even with --cleanenv, and values may contain commas.
_ctr_env() {
    if [[ "$(basename "${APPTAINER_BIN}")" == "singularity" ]]; then
        export "SINGULARITYENV_$1=$2"
    else
        export "APPTAINERENV_$1=$2"
    fi
}

# _zenodo_get DIR DOI [FOLLOW_UP_CMD] -> download a Zenodo record into DIR via the image
_zenodo_get() {
    local cmd="/app/.venv/bin/zenodo_get -d '$2'${3:+ && $3}"
    if [[ "${RUNTIME}" == "docker" ]]; then
        docker run --rm \
            --user "$(id -u):$(id -g)" \
            -e HOME=/tmp \
            --entrypoint /bin/bash \
            -v "$1:/data" \
            -w /data \
            "${IMAGE_FULL}" \
            -c "${cmd}"
    else
        "${APPTAINER_BIN}" exec --cleanenv --bind "$1:/data" --pwd /data "${SIF_PATH}" /bin/bash -c "${cmd}"
    fi
}

# ---------------------------------------------------------------------------
# Runtime-specific setup
# ---------------------------------------------------------------------------
if [[ "${RUNTIME}" == "shifter" ]]; then
    # Shifter (NERSC/Perlmutter): global filesystems are auto-mounted.
    SHIFTER_ARGS=(
        "--image=docker:${IMAGE_FULL}"
        "--env=METATLAS2_IMAGE_TAG=${IMAGE_TAG}"
        "--env=METATLAS_DATA_DIR=${METATLAS_DATA_DIR}"
        "--env=HOME=${HOME}"
        "--env=JUPYTERHUB_SERVICE_PREFIX=${JUPYTERHUB_SERVICE_PREFIX:-/}"
        "--env=PYTHONPATH=${PYTHONPATH_VALUE}"
        # Shifter keeps your working directory, and python -m puts it first on sys.path: run from
        # inside a checkout, its metatlas2/ would shadow the image's (or the --dev repo's) code.
        "--env=PYTHONSAFEPATH=1"
    )
    # Progress-tracking overrides (see docs/progress_tracking.md), passed on only when set.
    for _var in METATLAS2_PROGRESS METATLAS2_PROGRESS_DIR METATLAS2_PROGRESS_SHEET_ID; do
        if [[ -n "${!_var:-}" ]]; then SHIFTER_ARGS+=("--env=${_var}=${!_var}"); fi
    done
    [[ "${DEV_MODE}" == "true" && "${SUBCOMMAND}" != "update-tags" ]] && echo "Dev mode enabled: using local repo scripts at ${REPO_DIR}/scripts"

    if [[ "${IMAGE_TAG}" != "latest" && "${SUBCOMMAND}" != "update-tags" ]]; then
        KERNEL_DIR="${HOME}/.local/share/jupyter/kernels/metatlas2-${IMAGE_TAG}"
        if [[ ! -d "${KERNEL_DIR}" ]]; then
            echo "Registering Jupyter kernel spec for ${IMAGE_TAG} ..."
            "${SCRIPT_DIR}/install_kernels.sh" --tag "${IMAGE_TAG}"
        fi
    fi
else
    # Portable mode. Always run the current image: a cached copy of the tag may be stale.
    if [[ "${RUNTIME}" == "docker" ]]; then
        if ! docker pull -q "${IMAGE_FULL}" >/dev/null; then
            docker image inspect "${IMAGE_FULL}" &>/dev/null \
                || die "Error: could not pull ${IMAGE_FULL} and no local copy exists."
            echo "Warning: could not pull ${IMAGE_FULL}; using the cached local copy." >&2
        fi
    else
        _prepare_apptainer_image
    fi

    if [[ "${SANDBOX_MODE}" == "true" ]]; then
        if [[ ! -d "${SANDBOX_DIR}/raw_data" ]] || _stamp_stale "${SANDBOX_STAMP}" "${ZENODO_SANDBOX_DATA_DOI}"; then
            echo "Downloading sandbox data package from Zenodo..."
            rm -rf "${SANDBOX_DIR}"
            mkdir -p "${SANDBOX_DIR}"
            _zenodo_get "${SANDBOX_DIR}" "${ZENODO_SANDBOX_DATA_DOI}" \
                "tar -xzf metatlas2-sandbox-data.tar.gz --strip-components=1 && rm metatlas2-sandbox-data.tar.gz"
            echo "${ZENODO_SANDBOX_DATA_DOI}" > "${SANDBOX_STAMP}"
        fi

        echo "Resetting sandbox database and outputs..."
        rm -rf "${SANDBOX_DIR}/databases/main_db" "${SANDBOX_DIR}/projects" "${SANDBOX_DIR}/configs" "${SANDBOX_DIR}/logs"
        mkdir -p "${SANDBOX_DIR}/databases/modelseed_db"
        cp "${REPO_DIR}/sandbox/inputs/modelseed.tsv" "${SANDBOX_DIR}/databases/modelseed_db/modelseed.tsv"

        # Fresh copy of the workflow notebook, pointed at the kernel registered by 'jupyter'.
        KERNEL_NAME="metatlas2"; [[ "${IMAGE_TAG}" == "latest" ]] || KERNEL_NAME="metatlas2-${IMAGE_TAG}"
        sed "s/\"name\": \"metatlas2\"/\"name\": \"${KERNEL_NAME}\"/" \
            "${REPO_DIR}/sandbox/sandbox_workflow.ipynb" > "${SANDBOX_DIR}/sandbox_workflow.ipynb"
    else
        # Local runs: make sure the main DuckDB is present and current. The
        # sandbox builds its own DB from scratch in the workflow notebook.
        MAIN_DB_DIR="${METATLAS_DATA_DIR}/databases/main_db"
        MAIN_DB_PATH="${MAIN_DB_DIR}/metatlas.duckdb"

        if [[ "${SKIP_DB_UPDATE}" == "true" ]]; then
            if [[ -f "${MAIN_DB_PATH}" ]]; then
                echo "Skipping main database update check (--skip-db-update)."
            else
                echo "Warning: no main database at ${MAIN_DB_PATH}; skipping download as requested (--skip-db-update)." >&2
            fi
        elif [[ ! -f "${MAIN_DB_PATH}" ]] || _stamp_stale "${MAIN_DB_DIR}/.zenodo_version" "${ZENODO_MAIN_DB_DOI}"; then
            echo "Downloading metatlas main database from Zenodo..."
            echo "  DOI: ${ZENODO_MAIN_DB_DOI}"
            echo "  Destination: ${MAIN_DB_PATH}"
            [[ ! -f "${MAIN_DB_PATH}" ]] || echo "  This replaces your current copy, including any atlases you added. Use --skip-db-update to keep it."
            mkdir -p "${MAIN_DB_DIR}"
            _zenodo_get "${MAIN_DB_DIR}" "${ZENODO_MAIN_DB_DOI}"

            [[ -f "${MAIN_DB_PATH}" ]] || die \
                "Error: Download completed but metatlas.duckdb not found in ${MAIN_DB_DIR}." \
                "Check that the Zenodo deposit contains a file named 'metatlas.duckdb'."

            echo "${ZENODO_MAIN_DB_DOI}" > "${MAIN_DB_DIR}/.zenodo_version"
            echo "Main database download complete."
            echo ""
        else
            echo "Main database is up-to-date (${MAIN_DB_PATH})."
        fi
    fi

    if [[ "${RUNTIME}" == "docker" ]]; then
        DOCKER_ARGS=(
            "--rm"
            "-e" "METATLAS2_IMAGE_TAG=${IMAGE_TAG}"
            "-e" "METATLAS2_PORTABLE=true"
            "-e" "METATLAS_DATA_DIR=${METATLAS_DATA_DIR}"
            "-e" "HOME=${HOME}"
            "-e" "USER=${USER:-$(id -un)}"
            "-e" "PYTHONPATH=${PYTHONPATH_VALUE}"
            "-e" "PYTHONSAFEPATH=1"
            "-e" "NUMBA_CACHE_DIR=${METATLAS_DATA_DIR}/.numba_cache"
            "-e" "MPLCONFIGDIR=${METATLAS_DATA_DIR}/.matplotlib_cache"
            "-v" "${METATLAS_DATA_DIR}:${METATLAS_DATA_DIR}"
            # Not the image's WORKDIR (/app): python -c/-m put the working directory
            # first on sys.path, which would shadow the --dev repo mount.
            "-w" "${METATLAS_DATA_DIR}"
            "--user" "$(id -u):$(id -g)"
        )
        # Forward JUPYTERHUB_SERVICE_PREFIX only when set (i.e. on JupyterHub).
        [[ -n "${JUPYTERHUB_SERVICE_PREFIX:-}" ]] && \
            DOCKER_ARGS+=("-e" "JUPYTERHUB_SERVICE_PREFIX=${JUPYTERHUB_SERVICE_PREFIX}")
        # rclone config (Google Drive upload on non-NERSC systems).
        [[ -d "${HOME}/.config/rclone" ]] && \
            DOCKER_ARGS+=("-v" "${HOME}/.config/rclone:${HOME}/.config/rclone:ro")
        if [[ "${DEV_MODE}" == "true" ]]; then
            DOCKER_ARGS+=("-v" "${REPO_DIR}:${REPO_DIR}:ro" "-e" "METATLAS2_REPO_DIR=${REPO_DIR}")
            echo "Dev mode enabled: using local repo at ${REPO_DIR}"
        fi
    else
        # Apptainer runs as you and binds $HOME (so ~/.config/rclone works)
        # automatically. --cleanenv keeps host Python/conda variables out.
        APPTAINER_ARGS=("--cleanenv" "--bind" "${METATLAS_DATA_DIR}:${METATLAS_DATA_DIR}")
        _ctr_env METATLAS2_IMAGE_TAG "${IMAGE_TAG}"
        _ctr_env METATLAS2_PORTABLE true
        _ctr_env METATLAS_DATA_DIR "${METATLAS_DATA_DIR}"
        _ctr_env USER "${USER:-$(id -un)}"
        _ctr_env PYTHONPATH "${PYTHONPATH_VALUE}"
        _ctr_env PYTHONSAFEPATH 1  # the working directory is mounted: never import code from it
        _ctr_env NUMBA_CACHE_DIR "${METATLAS_DATA_DIR}/.numba_cache"
        _ctr_env MPLCONFIGDIR "${METATLAS_DATA_DIR}/.matplotlib_cache"
        _ctr_env LANG "C.UTF-8"
        # $HOME is mounted: don't let packages in ~/.local shadow the image's.
        _ctr_env PYTHONNOUSERSITE 1
        if [[ "${DEV_MODE}" == "true" ]]; then
            APPTAINER_ARGS+=("--bind" "${REPO_DIR}:${REPO_DIR}:ro")
            _ctr_env METATLAS2_REPO_DIR "${REPO_DIR}"
            echo "Dev mode enabled: using local repo at ${REPO_DIR}"
        fi
    fi
fi

# run_in_container EXECUTABLE ARGS... — run EXECUTABLE (a path inside the image)
run_in_container() {
    local exe="$1"; shift
    case "${RUNTIME}" in
        shifter)   shifter "${SHIFTER_ARGS[@]}" "${exe}" "$@" ;;
        docker)    docker run "${DOCKER_ARGS[@]}" --entrypoint "${exe}" "${IMAGE_FULL}" "$@" ;;
        apptainer) "${APPTAINER_BIN}" exec "${APPTAINER_ARGS[@]}" "${SIF_PATH}" "${exe}" "$@" ;;
    esac
}

# _docker_resources_note — on Docker, say how much memory/CPU the containers get.
_docker_resources_note() {
    local info mem_bytes ncpu mem_gib
    info="$(docker info --format '{{.MemTotal}} {{.NCPU}}' 2>/dev/null || true)"
    mem_bytes="${info%% *}"; ncpu="${info##* }"
    [[ "${mem_bytes}" =~ ^[0-9]+$ && "${ncpu}" =~ ^[0-9]+$ ]] || return 0
    mem_gib=$(( mem_bytes / 1073741824 ))
    echo "Docker resources: ${mem_gib} GiB memory, ${ncpu} CPUs."
    if [[ ${mem_gib} -lt 8 ]]; then
        echo "Warning: Docker can use only ${mem_gib} GiB of memory; large projects may be killed." >&2
        echo "         Raise it in Docker Desktop > Settings > Resources (16 GiB or more recommended)." >&2
    fi
}

# ---------------------------------------------------------------------------
# Python call builders for the lightweight "routine" subcommands
# ---------------------------------------------------------------------------
_arg() { _parse_arg "$1" ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}; }   # value of --key in SUB_ARGS
_opt() { _py_str "$(_arg "$1")"; }                             # same, as a Python literal (None if empty)
_sub_has_flag() { _has_flag "$1" ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}; }

build_py_call() {
    local cfg ow custom deftag
    case "${SUBCOMMAND}" in
        standards-annotation)
            cfg="$(_arg --config_path)"
            deftag="True"
            if _sub_has_flag --no-default-tag; then deftag="False"; fi
            PY_CALL="from metatlas2.standards_annotation.run_standards_annotation import run_standards_annotation; run_standards_annotation('${cfg}', default_tag=${deftag})"
            ;;
        add-compounds)
            cfg="$(_arg --input_csv)"
            [[ -n "${cfg}" ]] || die "Error: add-compounds requires --input_csv FILE."
            ow="False"
            if _sub_has_flag --overwrite_db; then ow="True"; fi
            PY_CALL="from metatlas2.shared_tools.add_compounds_to_db import add_compounds_to_db; add_compounds_to_db('${cfg}', overwrite_db=${ow})"
            ;;
        add-atlases)
            custom="False"
            if _sub_has_flag --custom; then custom="True"; fi
            PY_CALL="from metatlas2.shared_tools.add_atlases_to_db import add_atlases_to_db; add_atlases_to_db('$(_arg --config_path)', custom=${custom})"
            ;;
        add-msms-refs)
            PY_CALL="from metatlas2.shared_tools.add_msms_refs_to_db import add_msms_refs_to_db; add_msms_refs_to_db('$(_arg --config_path)')"
            ;;
        get-db-table)
            PY_CALL="from metatlas2.shared_tools.get_db_table import export_table_to_csv; export_table_to_csv('$(_arg --table-name)', output_path=$(_opt --output_path), database_path=$(_opt --database_path))"
            ;;
        get-atlases)
            if [[ "${SUB_ARGS[0]:-}" == "fetch" ]]; then
                PY_CALL="from metatlas2.shared_tools.get_atlases_from_db import get_atlases, _parse_csv_values; get_atlases(atlas_uids=_parse_csv_values('$(_arg --atlas_uids)'), output_path=$(_opt --output_path), database_path=$(_opt --database_path))"
            else
                PY_CALL="from metatlas2.shared_tools.get_atlases_from_db import query_atlases; query_atlases(database_path=$(_opt --database_path), chromatography=$(_opt --chromatography), polarity=$(_opt --polarity), atlas_category=$(_opt --atlas_category), atlas_name=$(_opt --atlas_name), created_by=$(_opt --created_by))"
            fi
            ;;
    esac
}

# _drain_sbatch_queue FILE — submit MZmine jobs queued by the untargeted pipeline.
# Each line: <sbatch file>\t<job-id file>\t<prefix>. Runs on the host because
# sbatch is not available inside the container.
_drain_sbatch_queue() {
    local queue="$1" sbatch_file job_id_file prefix out job_id
    if [[ -s "${queue}" ]]; then
        while IFS=$'\t' read -r sbatch_file job_id_file prefix; do
            [[ -n "${sbatch_file}" ]] || continue
            if out="$(sbatch --parsable "${sbatch_file}" 2>&1)"; then
                job_id="${out%%;*}"
                echo "${prefix}=${job_id}" > "${job_id_file}"
                echo "Submitted MZmine job ${job_id} for ${prefix}"
            else
                echo "ERROR: sbatch failed for ${sbatch_file}: ${out}" >&2
            fi
        done < "${queue}"
    fi
    rm -f "${queue}"
}

# _free_port START -> first port >= START that nothing on this host is listening on
_free_port() {
    local p="$1" last=$(( $1 + 50 ))
    while [[ ${p} -lt ${last} ]]; do
        if ! (exec 3<>"/dev/tcp/127.0.0.1/${p}") 2>/dev/null; then
            echo "${p}"; return 0
        fi
        p=$((p+1))
    done
    die "Error: no free port found in ${1}-$((last-1)); pass --port PORT."
}

# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------
case "${SUBCOMMAND}" in
    untargeted)
        UNT_ARGS=(${SUB_ARGS[@]+"${SUB_ARGS[@]}"})
        QUEUE_FILE=""
        if [[ "${SUB_ARGS[0]:-}" == "run" ]] \
            && ! _sub_has_flag --dry_run && ! _sub_has_flag --dry-run \
            && command -v sbatch &>/dev/null; then
            QUEUE_DIR="${HOME}/.metatlas2/untargeted_sbatch_queue"
            mkdir -p "${QUEUE_DIR}"
            QUEUE_FILE="$(mktemp "${QUEUE_DIR}/queue_XXXXXX")"
            UNT_ARGS+=("--sbatch_queue_file" "${QUEUE_FILE}")
            [[ "${RUNTIME}" == "docker" ]] && DOCKER_ARGS+=("-v" "${QUEUE_DIR}:${QUEUE_DIR}")
        fi
        set +e
        run_in_container /app/.venv/bin/python -m metatlas2.untargeted.run_untargeted_pipeline \
            ${UNT_ARGS[@]+"${UNT_ARGS[@]}"}
        UNT_RC=$?
        set -e
        # Submit queued MZmine jobs even if a later pipeline step failed.
        [[ -n "${QUEUE_FILE}" ]] && _drain_sbatch_queue "${QUEUE_FILE}"
        exit "${UNT_RC}"
        ;;

    update-tags)  # Shifter only (portable mode rejected above)
        run_in_container /app/.venv/bin/python -m metatlas2.shared_tools.update_tags \
            ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
        ;;

    progress)  # Shifter only (portable mode rejected above)
        run_in_container /app/.venv/bin/python -m metatlas2.progress.run_progress \
            ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
        ;;

    jupyter)  # Portable mode only (Shifter rejected above)
        # Kernel name must match what notebook_generator.py writes into the
        # generated curation notebooks: metatlas2 for latest, else metatlas2-<tag>.
        KERNEL_NAME="metatlas2"; [[ "${IMAGE_TAG}" == "latest" ]] || KERNEL_NAME="metatlas2-${IMAGE_TAG}"
        JUPYTER_TOKEN=""
        JUPYTER_IP="0.0.0.0"
        if [[ "${RUNTIME}" == "apptainer" ]]; then
            # Apptainer shares the host network, which on an HPC system is shared
            # with other users: use a free port and require a random token.
            JUPYTER_PORT="$(_free_port "${JUPYTER_PORT}")"
            JUPYTER_TOKEN="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
        fi
        URL_PATH="${JUPYTER_DEFAULT_URL:-/lab}${JUPYTER_TOKEN:+?token=${JUPYTER_TOKEN}}"
        echo "=========================================="
        echo "Metatlas2 JupyterLab (portable mode, ${RUNTIME})"
        echo "=========================================="
        echo ""
        echo "Data dir: ${METATLAS_DATA_DIR}"
        echo "Kernel:   ${KERNEL_NAME} (${IMAGE_FULL})"
        echo ""
        echo "Open your browser at:"
        echo "   http://localhost:${JUPYTER_PORT}${URL_PATH}"
        if [[ "${RUNTIME}" == "apptainer" ]]; then
            echo ""
            echo "From your laptop, first open a tunnel (keep it open while you work):"
            echo "   ssh -L ${JUPYTER_PORT}:$(hostname):${JUPYTER_PORT} -L 8050:$(hostname):8050 ${USER:-$(id -un)}@<login host>"
            echo "If the curation notebook says the GUI is on a port other than 8050,"
            echo "add -L <port>:$(hostname):<port> to that command."
        fi
        echo ""
        echo "Press Ctrl+C to stop"
        echo "=========================================="
        echo ""

        JUPYTER_CMD="
            mkdir -p '${METATLAS_DATA_DIR}/.jupyter_data/kernels' \
            && /app/.venv/bin/python -m ipykernel install \
                --name '${KERNEL_NAME}' \
                --display-name 'metatlas2 (${IMAGE_TAG})' \
                --prefix '${METATLAS_DATA_DIR}/.jupyter_data' >/dev/null \
            && JUPYTER_DATA_DIR='${METATLAS_DATA_DIR}/.jupyter_data' \
               JUPYTER_CONFIG_DIR='${METATLAS_DATA_DIR}/.jupyter_config' \
               IPYTHONDIR='${METATLAS_DATA_DIR}/.ipython' \
               /app/.venv/bin/jupyter lab \
                --ip=${JUPYTER_IP} \
                --port=${JUPYTER_PORT} \
                --ServerApp.port_retries=0 \
                --no-browser \
                --allow-root \
                --IdentityProvider.token='${JUPYTER_TOKEN}' \
                --ServerApp.password='' \
                --ServerApp.root_dir='${METATLAS_DATA_DIR}' \
                --MultiKernelManager.default_kernel_name='${KERNEL_NAME}' \
                ${JUPYTER_DEFAULT_URL:+--ServerApp.default_url='${JUPYTER_DEFAULT_URL}'}
        "
        if [[ "${RUNTIME}" == "docker" ]]; then
            docker run -it \
                "${DOCKER_ARGS[@]}" \
                -p "127.0.0.1:${JUPYTER_PORT}:${JUPYTER_PORT}" \
                -p "127.0.0.1:8050-8069:8050-8069" \
                --entrypoint /bin/bash \
                "${IMAGE_FULL}" \
                -c "${JUPYTER_CMD}"
        else
            run_in_container /bin/bash -c "${JUPYTER_CMD}"
        fi
        ;;

    submit)  # Shifter only (portable mode rejected above)
        TMPSCRIPT="$(mktemp /tmp/metatlas2_XXXXXX)"
        # shellcheck disable=SC2064
        trap "rm -f '${TMPSCRIPT}'" EXIT
        shifter "${SHIFTER_ARGS[@]}" --entrypoint \
            "${PASSTHROUGH_ARGS[@]}" --script-only --output "${TMPSCRIPT}"
        sbatch "${TMPSCRIPT}"
        ;;

    convert-raw)
        # raw -> mzML -> h5 converter. The orchestrator runs on the HOST (ThermoRawFileParser
        # has its own shifter image and shifter can't run inside a container) with plain
        # python3.11 (standard library only); the mzML -> h5 step runs in this image.
        [[ "${RUNTIME}" == "shifter" ]] || die "Error: 'convert-raw' is only supported on NERSC/Shifter systems."
        HOST_PY="${METATLAS2_HOST_PYTHON:-/usr/bin/python3.11}"
        [[ -x "${HOST_PY}" ]] || die "Error: host Python not found: ${HOST_PY} (set METATLAS2_HOST_PYTHON)."
        # PYTHONSAFEPATH: import from REPO_DIR only, never from the caller's working directory.
        PYTHONPATH="${REPO_DIR}" PYTHONSAFEPATH=1 \
        METATLAS2_IMAGE="docker:${IMAGE_FULL}" \
        METATLAS2_CONTAINER_PYTHONPATH="${PYTHONPATH_VALUE}" \
            exec "${HOST_PY}" -m metatlas2.ingest.run_file_conversion ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
        ;;

    lims-sync)
        # Sync raw/mzML/h5 files on disk into the LIMS file tables (runs in the container).
        run_in_container /app/.venv/bin/python -m metatlas2.ingest.run_lims_file_sync \
            ${SUB_ARGS[@]+"${SUB_ARGS[@]}"}
        ;;

    add-compounds|add-atlases|add-msms-refs|get-atlases|get-db-table|standards-annotation)
        echo "Launching metatlas2 container to kick off routine '${SUBCOMMAND}' (tag=${IMAGE_TAG}, mode=${MODE}, runtime=${RUNTIME})..."
        build_py_call
        run_in_container /app/.venv/bin/python -c "${PY_CALL}"
        ;;

    *)  # main targeted pipeline
        if [[ "${SUBCOMMAND}" == "run" ]] && ! _sub_has_flag --log-to-stdout; then
            echo "=-------- Launching metatlas2 container (tag=${IMAGE_TAG}, mode=${MODE}, runtime=${RUNTIME})..."
        fi
        if [[ "${RUNTIME}" == "shifter" ]]; then
            shifter "${SHIFTER_ARGS[@]}" --entrypoint "${PASSTHROUGH_ARGS[@]}"
        else
            [[ "${RUNTIME}" == "docker" && "${SUBCOMMAND}" == "run" ]] && _docker_resources_note
            run_in_container /app/.venv/bin/python -m metatlas2.targeted.run_targeted_analysis \
                "${PASSTHROUGH_ARGS[@]}"
        fi
        ;;
esac
