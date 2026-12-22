"""Tests for the metatlas2.sh wrapper in portable mode (Docker and Apptainer).

The container runtimes are replaced by stubs that record their arguments, so
these tests check what the wrapper would run without starting a container.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

import metatlas2.shared_tools.paths as pth

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "metatlas2.sh"
ZENODO_MAIN_DB_DOI = next(
    line.split('"')[1]
    for line in SCRIPT.read_text(encoding="utf-8").splitlines()
    if line.startswith("ZENODO_MAIN_DB_DOI=")
)


def _make_env(tmp_path: Path, runtime: str) -> tuple[dict[str, str], Path, Path]:
    """Build a PATH with a stub runtime, a data dir with a current main DB and a config."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for command in ("dirname", "basename", "id", "cat", "mkdir", "mv", "rm", "tr", "sed", "awk", "od", "hostname", "touch"):
        target = Path("/usr/bin") / command
        if not target.exists():
            target = Path("/bin") / command
        (bin_dir / command).symlink_to(target)

    log = tmp_path / "runtime_args.txt"
    stub = '#!/bin/bash\nprintf "%s\\n" "$@" >> "$RUNTIME_ARGS_FILE"\n'
    if runtime in ("docker", "shifter"):
        (bin_dir / runtime).write_text(stub, encoding="utf-8")
        (bin_dir / runtime).chmod(0o755)
    else:
        # 'pull' must create the output file; registry lookups are answered by a curl stub.
        (bin_dir / "apptainer").write_text(
            stub + 'echo "ENV PYTHONSAFEPATH=${APPTAINERENV_PYTHONSAFEPATH:-}" >> "$RUNTIME_ARGS_FILE"\n'
            'if [[ "$1" == pull ]]; then touch "$3"; fi\n', encoding="utf-8"
        )
        (bin_dir / "apptainer").chmod(0o755)
        (bin_dir / "curl").write_text(
            '#!/bin/bash\ncase "$*" in\n'
            '  *ghcr.io/token*) echo \'{"token":"t"}\' ;;\n'
            '  *manifests*) printf "docker-content-digest: sha256:abc\\r\\n" ;;\n'
            "esac\n",
            encoding="utf-8",
        )
        (bin_dir / "curl").chmod(0o755)

    data_dir = tmp_path / "data"
    main_db_dir = data_dir / "databases" / "main_db"
    main_db_dir.mkdir(parents=True)
    (main_db_dir / "metatlas.duckdb").touch()
    (main_db_dir / ".zenodo_version").write_text(ZENODO_MAIN_DB_DOI + "\n", encoding="utf-8")
    (data_dir / "configs").mkdir()
    (data_dir / "configs" / "atlases.yaml").touch()

    env = {
        "PATH": str(bin_dir),
        "HOME": str(tmp_path),
        "USER": "tester",
        "METATLAS_DATA_DIR": str(data_dir),
        "METATLAS2_RUNTIME": runtime,
        "RUNTIME_ARGS_FILE": str(log),
    }
    return env, data_dir, log


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["/bin/bash", str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
    )


def test_docker_add_atlases_forwards_custom_flag_and_overrides_entrypoint(tmp_path: Path) -> None:
    env, data_dir, log = _make_env(tmp_path, "docker")
    result = _run(env, "add-atlases", "--config_path", "atlases.yaml", "--custom")
    assert result.returncode == 0, result.stderr

    args = log.read_text(encoding="utf-8").splitlines()
    run_args = args[args.index("run"):]
    # The image's ENTRYPOINT is the targeted CLI: routines must replace it.
    assert run_args[run_args.index("--entrypoint") + 1] == "/app/.venv/bin/python"
    # The working directory must not be the image's /app (it would shadow --dev).
    assert run_args[run_args.index("-w") + 1] == str(data_dir)
    py_call = run_args[run_args.index("-c") + 1]
    assert f"add_atlases_to_db('{data_dir}/configs/atlases.yaml', custom=True)" in py_call


def test_docker_rejects_config_path_outside_configs(tmp_path: Path) -> None:
    env, _, _ = _make_env(tmp_path, "docker")
    result = _run(env, "add-atlases", "--config_path", "/elsewhere/atlases.yaml")
    assert result.returncode == 1
    assert "not a path" in result.stderr


def test_docker_run_does_not_publish_gui_ports(tmp_path: Path) -> None:
    env, _, log = _make_env(tmp_path, "docker")
    result = _run(env, "run", "--config", "atlases.yaml", "--project", "a_b_c_d_e")
    assert result.returncode == 0, result.stderr
    args = log.read_text(encoding="utf-8").splitlines()
    assert "-p" not in args[args.index("run"):]


def test_apptainer_runs_python_in_cached_image(tmp_path: Path) -> None:
    env, data_dir, log = _make_env(tmp_path, "apptainer")
    result = _run(env, "get-atlases", "query", "--polarity", "POS")
    assert result.returncode == 0, result.stderr

    sif = data_dir / ".apptainer" / "metatlas2_latest.sif"
    assert sif.exists()
    assert (data_dir / ".apptainer" / "metatlas2_latest.sif.digest").read_text().strip() == "sha256:abc"
    args = log.read_text(encoding="utf-8").splitlines()
    assert "docker://ghcr.io/biorack/metatlas2@sha256:abc" in args
    exec_args = args[args.index("exec"):]
    assert exec_args[:4] == ["exec", "--cleanenv", "--bind", f"{data_dir}:{data_dir}"]
    assert exec_args[exec_args.index(str(sif)) + 1] == "/app/.venv/bin/python"

    # A second run with the same registry digest reuses the image.
    log.unlink()
    assert _run(env, "get-atlases", "query").returncode == 0
    assert "pull" not in log.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("runtime, expected", [
    ("shifter", "--env=PYTHONSAFEPATH=1"),
    ("docker", "PYTHONSAFEPATH=1"),
    ("apptainer", "ENV PYTHONSAFEPATH=1"),
])
def test_container_python_never_imports_from_the_working_directory(tmp_path: Path, runtime: str,
                                                                   expected: str) -> None:
    """python -m puts the working directory first on sys.path: run from inside a checkout, its
    metatlas2/ would replace the image's code (and the --dev repo's) without --dev."""
    env, _, log = _make_env(tmp_path, runtime)
    result = _run(env, "get-atlases", "query", "--polarity", "POS")
    assert result.returncode == 0, result.stderr
    assert expected in log.read_text(encoding="utf-8").splitlines()


def test_portable_mode_rejects_submit(tmp_path: Path) -> None:
    env, _, _ = _make_env(tmp_path, "apptainer")
    result = _run(env, "submit", "--config", "atlases.yaml", "--project", "a_b_c_d_e")
    assert result.returncode == 1
    assert "only supported on NERSC" in result.stderr


def test_portable_mode_rejects_progress(tmp_path: Path) -> None:
    env, _, log = _make_env(tmp_path, "docker")
    result = _run(env, "progress", "sync")
    assert result.returncode == 1
    assert "only available on NERSC" in result.stderr
    assert not log.exists()


def test_no_subcommand_prints_usage(tmp_path: Path) -> None:
    env, _, _ = _make_env(tmp_path, "docker")
    result = _run(env)
    assert result.returncode == 0
    assert "Usage:" in result.stdout


@pytest.mark.parametrize("portable, expected", [("true", "exports"), (None, "home")])
def test_default_export_dir(monkeypatch, tmp_path: Path, portable, expected) -> None:
    monkeypatch.setenv("METATLAS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    if portable:
        monkeypatch.setenv("METATLAS2_PORTABLE", portable)
    else:
        monkeypatch.delenv("METATLAS2_PORTABLE", raising=False)
    want = tmp_path / "data" / "exports" if expected == "exports" else tmp_path / "home"
    assert pth.default_export_dir() == want
