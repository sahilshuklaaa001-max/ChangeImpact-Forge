"""Docker-only isolated execution environment for running repository tests."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal

ExecutionMode = Literal["docker", "test_fixture"]

_IGNORED_COPY_DIRS = {
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "tmp",
    ".git",
    ".aws",
    ".ssh",
    ".azure",
    ".config",
    ".streamlit",
}

_SENSITIVE_NAMES = {"credentials", "credentials.json", "credentials.yaml", "credentials.yml", "secrets", "secrets.json", "secrets.toml", ".netrc", ".npmrc", ".pypirc", "config.json", "config.yaml", "config.yml", "config.toml", "settings.json"}
_SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}
_PROJECT_TMP = Path(__file__).resolve().parents[1] / "tmp" / "sandbox"
_REPORT_DISCLOSURE = "Container-produced test reports are untrusted observations, not independent validation."
_CREDENTIAL_PATTERN = re.compile(
    rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
    rb"\bAKIA[0-9A-Z]{16}\b|\bsk-[A-Za-z0-9_-]{20,}\b|"
    rb"\bAIza[A-Za-z0-9_-]{20,}\b|\bgh[pousr]_[A-Za-z0-9_]{20,}\b|"
    rb"(?i:(?:password|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*['\"][^'\"\r\n]{8,}['\"])"
)


class SandboxError(RuntimeError):
    """Raised when Docker is unavailable or sandbox setup/execution fails."""


@dataclass(frozen=True)
class SandboxConfig:
    """Configuration controlling strict Docker container isolation."""

    docker_image: str = "changeimpact-forge-sandbox:py313"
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
        ignored = {name for name in names if name.lower() in _IGNORED_COPY_DIRS or name.lower() in _SENSITIVE_NAMES or name.lower() == ".env" or name.lower().startswith(".env.") or Path(name).suffix.lower() in _SENSITIVE_SUFFIXES}
        dir_path = Path(directory)
        for name in names:
            candidate = dir_path / name
            if candidate.is_symlink() or (hasattr(candidate, "is_junction") and candidate.is_junction()):
                ignored.add(name)
        return ignored

    def _checked_copy(source: str, target: str) -> str:
        # Fail closed for recognized credential patterns before copying a file.
        # Pattern matching cannot establish that arbitrary source is secret-free.
        with open(source, "rb") as stream:
            tail = b""
            while chunk := stream.read(65536):
                window = tail + chunk
                if _CREDENTIAL_PATTERN.search(window):
                    raise SandboxError("Credential-like content detected; sandbox copy refused")
                tail = window[-512:]
        return shutil.copy2(source, target)

    shutil.copytree(src, destination, ignore=_ignore, copy_function=_checked_copy, dirs_exist_ok=True)


def _resolve_git_executable() -> str:
    found = shutil.which("git")
    if found:
        return found
    default_win_git = Path(r"C:\Program Files\Git\cmd\git.exe")
    if default_win_git.is_file():
        return str(default_win_git)
    return "git"


def _safe_extra_file(workspace: Path, rel_path: str) -> Path:
    posix = PurePosixPath(rel_path.replace("\\", "/"))
    windows = PureWindowsPath(rel_path)
    if not rel_path or posix.is_absolute() or windows.drive or windows.root or ".." in posix.parts:
        raise SandboxError("Unsafe extra file path")
    target = workspace
    for part in posix.parts:
        target = target / part
        if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
            raise SandboxError("Symlinks are not allowed in extra file paths")
    if not target.resolve().is_relative_to(workspace.resolve()) or target.exists():
        raise SandboxError("Extra file path escapes workspace or already exists")
    return target


def _prepare_workspace_permissions(workspace: Path) -> None:
    """Allow the non-root container user to read the disposable copy."""
    root = workspace.resolve(strict=True)
    for directory, dirs, files in os.walk(workspace, followlinks=False):
        current = Path(directory)
        if current.is_symlink() or not current.resolve().is_relative_to(root):
            raise SandboxError("Unsafe workspace directory")
        for name in dirs:
            path = current / name
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                raise SandboxError("Unsafe workspace directory")
        current.chmod(0o755)
        for name in files:
            path = current / name
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                raise SandboxError("Unsafe workspace file")
            path.chmod(0o755 if path.stat().st_mode & 0o111 else 0o644)


def _git_workspace_env(workspace: Path) -> dict[str, str]:
    env = {key: os.environ[key] for key in ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ}
    env.update({"GIT_CEILING_DIRECTORIES": str(workspace.parent), "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"})
    return env


def _patch_newline(workspace: Path, patch_text: str) -> str:
    """Match patch line endings to existing copied files without changing them."""
    styles: set[str] = set()
    for line in patch_text.splitlines():
        if not line.startswith("--- "):
            continue
        raw = line[4:].strip()
        if raw == "/dev/null":
            continue
        relative = raw[2:] if raw.startswith("a/") else raw
        target = workspace / relative
        if not target.is_file():
            continue
        if target.is_symlink() or not target.resolve().is_relative_to(workspace.resolve()):
            raise SandboxError("Unsafe patch target")
        with target.open("rb") as stream:
            sample = stream.read(65536)
        index = sample.find(b"\n")
        if index >= 0:
            styles.add("\r\n" if index and sample[index - 1] == 13 else "\n")
    if len(styles) > 1:
        raise SandboxError("Patch targets have mixed line endings; refusing ambiguous application")
    return next(iter(styles), "\n")


def apply_patch(workspace: Path, patch_text: str) -> None:
    """Validate and apply a unified diff inside `workspace` using git apply."""
    if not patch_text.strip():
        raise SandboxError("Cannot apply an empty patch.")
    _validate_patch_paths(patch_text)

    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".patch",
        encoding="utf-8",
        newline=_patch_newline(workspace, patch_text),
        delete=False,
        dir=workspace.parent,
    ) as handle:
        handle.write(patch_text.replace("\r\n", "\n"))
        patch_file = Path(handle.name)

    try:
        proc = subprocess.run(
            [_resolve_git_executable(), "apply", "--whitespace=nowarn", str(patch_file)],
            cwd=workspace,
            env=_git_workspace_env(workspace),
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
        newline=_patch_newline(workspace, patch_text),
        delete=False,
        dir=workspace.parent,
    ) as handle:
        handle.write(patch_text.replace("\r\n", "\n"))
        patch_file = Path(handle.name)

    try:
        proc = subprocess.run(
            [_resolve_git_executable(), "apply", "-R", "--whitespace=nowarn", str(patch_file)],
            cwd=workspace,
            env=_git_workspace_env(workspace),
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

    if report_path.is_symlink():
        raise SandboxError("Untrusted test report must not be a symlink")
    if not report_path.is_file():
        return passed, failed, errored, skipped, details
    if report_path.stat().st_size > 2_000_000:
        raise SandboxError("Untrusted test report exceeds size limit")
    try:
        tree = ET.parse(report_path)
    except (ET.ParseError, OSError) as exc:
        raise SandboxError("Untrusted test report is unreadable or malformed") from exc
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
    return match.group(1) if match else "Unknown"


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
        container_name: str | None = None,
    ) -> list[str]:
        """Construct a hardened Docker run command with network/FS/resource limits."""
        pythonpath = "/workspace/src:/workspace" if (workspace / "src").is_dir() else "/workspace"
        pytest_args = list(test_targets or [])
        return [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            *( ["--name", container_name] if container_name else [] ),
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

        if any(path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()) for path in (_PROJECT_TMP.parent, _PROJECT_TMP)):
            raise SandboxError("Sandbox temporary directory cannot be a symlink")
        _PROJECT_TMP.mkdir(parents=True, exist_ok=True)
        if not _PROJECT_TMP.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
            raise SandboxError("Sandbox temporary directory must remain inside the project")
        with tempfile.TemporaryDirectory(prefix="cif_sandbox_", dir=_PROJECT_TMP) as temp_root:
            temp_root_path = Path(temp_root)
            workspace = temp_root_path / "repo"
            report_dir = temp_root_path / "reports"
            report_dir.mkdir(parents=True, exist_ok=True)
            # Bind-mounted report directory must be writable by the container UID.
            # It contains no host secrets and its contents remain untrusted.
            report_dir.chmod(0o777)
            report_file = report_dir / "junit.xml"

            _copy_repo_to_workspace(repo_path, workspace)

            if patch_text:
                apply_patch(workspace, patch_text)

            if extra_files:
                for rel_path, content in extra_files.items():
                    target = _safe_extra_file(workspace, rel_path)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")

            _prepare_workspace_permissions(workspace)
            cmd = self.build_docker_command(
                workspace,
                report_dir,
                test_targets=test_targets,
                container_name=f"cif-{uuid.uuid4().hex}",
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
            try:
                name = cmd[cmd.index("--name") + 1]
                cleanup = subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=15, check=False)
                if cleanup.returncode and "no such container" not in cleanup.stderr.lower():
                    raise SandboxError("Timed-out container cleanup could not be confirmed")
            except (ValueError, IndexError, OSError, subprocess.TimeoutExpired) as cleanup_error:
                raise SandboxError("Timed-out container cleanup could not be confirmed") from cleanup_error

        duration = round(time.monotonic() - start, 3)
        passed, failed, errored, skipped, details = parse_junit_xml(report_file)

        return PytestRunResult(
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            timed_out=timed_out,
            duration_seconds=duration,
            execution_mode="docker",
            disclosure=_REPORT_DISCLOSURE,
            passed_tests=passed,
            failed_tests=failed,
            error_tests=errored,
            skipped_tests=skipped,
            failure_details=details,
        )
