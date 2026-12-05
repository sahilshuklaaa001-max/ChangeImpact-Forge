"""Docker-only isolated execution environment for running repository tests."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

ExecutionMode = Literal["docker"]

_IGNORED_COPY_DIRS = {
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "tmp",
}


class SandboxError(RuntimeError):
    """Raised when Docker is unavailable or sandbox setup/execution fails."""


@dataclass(frozen=True)
class SandboxConfig:
    """Configuration controlling strict Docker container isolation."""

    docker_image: str = "python:3.13-slim"
    timeout_seconds: float = 60.0
    memory_limit: str = "512m"
    cpus_limit: str = "1.0"
    pids_limit: int = 128


@dataclass
class PytestRunResult:
    """Structured result from executing Pytest inside an isolated Docker container."""

    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    duration_seconds: float
    execution_mode: ExecutionMode = "docker"
    disclosure: str | None = None
    passed_tests: set[str] = field(default_factory=set)
    failed_tests: set[str] = field(default_factory=set)
    error_tests: set[str] = field(default_factory=set)
    skipped_tests: set[str] = field(default_factory=set)
    failure_details: dict[str, tuple[str, str]] = field(default_factory=dict)


def docker_is_available() -> bool:
    """Return True if the Docker CLI is installed and the daemon responds."""
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _validate_patch_paths(patch_text: str) -> None:
    """Ensure every file path referenced in a unified diff stays within the workspace."""
    for line in patch_text.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            if len(parts) >= 4:
                candidates = [parts[2], parts[3]]
            else:
                raise SandboxError(f"Malformed diff header: {line!r}")
        elif line.startswith("--- ") or line.startswith("+++ "):
            target = line[4:].strip()
            if target == "/dev/null":
                continue
            candidates = [target]
        else:
            continue

        for raw in candidates:
            cleaned = raw
            if cleaned.startswith("a/") or cleaned.startswith("b/"):
                cleaned = cleaned[2:]
            cleaned = cleaned.replace("\\", "/")
            if cleaned.startswith("/") or (len(cleaned) >= 2 and cleaned[1] == ":"):
                raise SandboxError(f"Unsafe absolute path in patch: {raw!r}")
            posix = PurePosixPath(cleaned)
            if ".." in posix.parts or "." in posix.parts or not cleaned:
                raise SandboxError(f"Unsafe relative path in patch: {raw!r}")


def _copy_repo_to_workspace(source_repo: Path, destination: Path) -> None:
    src = Path(source_repo).resolve(strict=True)
    if not src.is_dir():
        raise SandboxError(f"Repository path is not a directory: {source_repo}")

    def _ignore(directory: str, names: list[str]) -> set[str]:
        ignored = {name for name in names if name in _IGNORED_COPY_DIRS}
        dir_path = Path(directory)
        for name in names:
            candidate = dir_path / name
            if candidate.is_symlink():
                ignored.add(name)
        return ignored

    shutil.copytree(src, destination, ignore=_ignore, dirs_exist_ok=True)


def _resolve_git_executable() -> str:
    found = shutil.which("git")
    if found:
        return found
    default_win_git = Path(r"C:\Program Files\Git\cmd\git.exe")
    if default_win_git.is_file():
        return str(default_win_git)
    return "git"


def apply_patch(workspace: Path, patch_text: str) -> None:
    """Validate and apply a unified diff inside `workspace` using git apply."""
    if not patch_text.strip():
        raise SandboxError("Cannot apply an empty patch.")
    _validate_patch_paths(patch_text)

    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".patch",
        encoding="utf-8",
        delete=False,
    ) as handle:
        handle.write(patch_text)
        patch_file = Path(handle.name)

    try:
        proc = subprocess.run(
            [_resolve_git_executable(), "apply", "--whitespace=nowarn", str(patch_file)],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise SandboxError(f"git apply failed: {detail}")
    except OSError as exc:
        raise SandboxError(f"Failed to invoke git apply: {exc}") from exc
    finally:
        patch_file.unlink(missing_ok=True)


def revert_patch(workspace: Path, patch_text: str) -> None:
    """Revert a previously applied unified diff inside `workspace`."""
    _validate_patch_paths(patch_text)
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".patch",
        encoding="utf-8",
        delete=False,
    ) as handle:
        handle.write(patch_text)
        patch_file = Path(handle.name)

    try:
        proc = subprocess.run(
            [_resolve_git_executable(), "apply", "-R", "--whitespace=nowarn", str(patch_file)],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise SandboxError(f"git apply -R failed: {detail}")
    except OSError as exc:
        raise SandboxError(f"Failed to invoke git apply -R: {exc}") from exc
    finally:
        patch_file.unlink(missing_ok=True)


def parse_junit_xml(report_path: Path) -> tuple[
    set[str],
    set[str],
    set[str],
    set[str],
    dict[str, tuple[str, str]],
]:
    """Extract passed, failed, errored, and skipped test IDs from JUnit XML."""
    passed: set[str] = set()
    failed: set[str] = set()
    errored: set[str] = set()
    skipped: set[str] = set()
    details: dict[str, tuple[str, str]] = {}

    if not report_path.is_file():
        return passed, failed, errored, skipped, details

    tree = ET.parse(report_path)
    root = tree.getroot()
    for testcase in root.iter("testcase"):
        classname = testcase.attrib.get("classname", "")
        name = testcase.attrib.get("name", "")
        test_id = f"{classname}::{name}" if classname else name

        failure_el = testcase.find("failure")
        error_el = testcase.find("error")
        skipped_el = testcase.find("skipped")

        if failure_el is not None:
            failed.add(test_id)
            err_type = _extract_exception_type(failure_el)
            details[test_id] = (err_type, (failure_el.text or failure_el.attrib.get("message", "")).strip())
        elif error_el is not None:
            errored.add(test_id)
            err_type = _extract_exception_type(error_el)
            details[test_id] = (err_type, (error_el.text or error_el.attrib.get("message", "")).strip())
        elif skipped_el is not None:
            skipped.add(test_id)
        else:
            passed.add(test_id)

    return passed, failed, errored, skipped, details


def _extract_exception_type(element: ET.Element) -> str:
    explicit = element.attrib.get("type", "").strip()
    if explicit and explicit not in {"pytest.fail", "failure", "error"}:
        return explicit.split(".")[-1]
    body = (element.text or "") + "\n" + element.attrib.get("message", "")
    match = re.search(r"([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Warning))", body)
    return match.group(1) if match else "AssertionError"


class SandboxRunner:
    """Runs Pytest exclusively inside a hardened, disposable Docker container."""

    def __init__(self, config: SandboxConfig | None = None) -> None:
        self.config = config or SandboxConfig()

    def build_docker_command(
        self,
        workspace: Path,
        report_dir: Path,
        *,
        test_targets: list[str] | None = None,
    ) -> list[str]:
        """Construct a hardened Docker run command with network/FS/resource limits."""
        pythonpath = "/workspace/src:/workspace" if (workspace / "src").is_dir() else "/workspace"
        pytest_args = list(test_targets or [])
        return [
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--user=65534:65534",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            f"--memory={self.config.memory_limit}",
            f"--cpus={self.config.cpus_limit}",
            f"--pids-limit={self.config.pids_limit}",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=128m",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-e",
            f"PYTHONPATH={pythonpath}",
            "-v",
            f"{workspace}:/workspace:ro",
            "-v",
            f"{report_dir}:/reports:rw",
            "-w",
            "/workspace",
            self.config.docker_image,
            "python",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--basetemp=/tmp/pytest",
            "--junitxml=/reports/junit.xml",
            *pytest_args,
        ]

    def run_pytest(
        self,
        repo_path: Path,
        *,
        patch_text: str | None = None,
        extra_files: dict[str, str] | None = None,
        test_targets: list[str] | None = None,
    ) -> PytestRunResult:
        """Copy `repo_path` into a temp workspace, apply optional patch/files, and run Pytest in Docker."""
        if not docker_is_available():
            raise SandboxError(
                "Docker is required for isolated execution of untrusted repository code, "
                "but Docker is unavailable. Direct host execution is disabled."
            )

        with tempfile.TemporaryDirectory(prefix="cif_sandbox_") as temp_root:
            temp_root_path = Path(temp_root)
            workspace = temp_root_path / "repo"
            report_dir = temp_root_path / "reports"
            report_dir.mkdir(parents=True, exist_ok=True)
            report_file = report_dir / "junit.xml"

            _copy_repo_to_workspace(repo_path, workspace)

            if patch_text:
                apply_patch(workspace, patch_text)

            if extra_files:
                for rel_path, content in extra_files.items():
                    cleaned = rel_path.replace("\\", "/").lstrip("/")
                    posix = PurePosixPath(cleaned)
                    if ".." in posix.parts:
                        raise SandboxError(f"Unsafe extra file path: {rel_path!r}")
                    target = workspace / posix.as_posix()
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")

            cmd = self.build_docker_command(
                workspace,
                report_dir,
                test_targets=test_targets,
            )
            return self._execute_docker(cmd=cmd, cwd=workspace, report_file=report_file)

    def _execute_docker(
        self,
        *,
        cmd: list[str],
        cwd: Path,
        report_file: Path,
    ) -> PytestRunResult:
        start = time.monotonic()
        timed_out = False
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=self.config.timeout_seconds,
                check=False,
            )
            exit_code = proc.returncode
            stdout = proc.stdout
            stderr = proc.stderr
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            exit_code = -1
            stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")

        duration = round(time.monotonic() - start, 3)
        passed, failed, errored, skipped, details = parse_junit_xml(report_file)

        return PytestRunResult(
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            timed_out=timed_out,
            duration_seconds=duration,
            execution_mode="docker",
            disclosure=None,
            passed_tests=passed,
            failed_tests=failed,
            error_tests=errored,
            skipped_tests=skipped,
            failure_details=details,
        )
