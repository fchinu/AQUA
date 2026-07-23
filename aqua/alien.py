"""Thin wrappers around the AliEn command line tools."""
from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

from .logger import get_logger

logger = get_logger("alien")


class AlienError(RuntimeError):
    """Raised when an AliEn command fails."""


def check_token() -> None:
    """Fail early and clearly if the AliEn client is unusable."""
    if shutil.which("alien_ls") is None:
        raise AlienError(
            "'alien_ls' not found in PATH. Load the O2Physics/alien environment "
            "before running AQUA (e.g. 'alienv enter ...' + 'alien-token-init')."
        )


def _run(cmd: list[str], timeout: int | None = None) -> str:
    logger.debug("exec: %s", " ".join(cmd))
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise AlienError(f"'{cmd[0]}' timed out after {timeout}s: {' '.join(cmd)}") from exc
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        raise AlienError(f"'{' '.join(cmd)}' failed (exit {exc.returncode}): {stderr}") from exc
    return result.stdout


def _clean_lines(output: str) -> list[str]:
    return [line.strip() for line in output.splitlines() if line.strip()]


def ls(directory: str, timeout: int | None = 600) -> list[str]:
    """List the entries of a Grid directory, without trailing slashes."""
    entries = _clean_lines(_run(["alien_ls", directory], timeout=timeout))
    return [entry.rstrip("/") for entry in entries]


def find(directory: str, pattern: str, timeout: int | None = 1800) -> list[str]:
    """Find files matching ``pattern`` below a Grid directory."""
    lines = _clean_lines(_run(["alien_find", directory, pattern], timeout=timeout))
    return [line for line in lines if line.startswith("/")]


def copy(remote: str, local: Path, timeout: int = 1800, retries: int = 2) -> None:
    """Copy a Grid file to a local destination, retrying on failure.

    ``timeout`` is a wall-clock deadline: ``alien_cp`` kills the transfer when
    it expires, however healthy it was, so size it for the slowest file of the
    production rather than the typical one.

    The file lands on a ``.part`` name and is renamed only once complete: a
    killed transfer must not leave behind a truncated file, which the next run
    would happily mistake for a finished download.
    """
    local.parent.mkdir(parents=True, exist_ok=True)
    partial = local.with_name(local.name + ".part")
    cmd = ["alien_cp", "-timeout", str(timeout), remote, f"file:{partial}"]

    last_error: Exception | None = None
    for attempt in range(1, retries + 2):
        try:
            _run(cmd, timeout=timeout * 2)
            if not partial.is_file() or partial.stat().st_size == 0:
                raise AlienError(f"alien_cp reported success but {partial} is missing or empty")
            partial.replace(local)
            return
        except AlienError as exc:
            last_error = exc
            partial.unlink(missing_ok=True)  # xrdcp cannot resume, so start clean
            if attempt <= retries:
                logger.warning("Attempt %d/%d failed for %s, retrying...", attempt, retries + 1, remote)
                time.sleep(5 * attempt)

    raise AlienError(f"Could not download {remote}: {last_error}")
