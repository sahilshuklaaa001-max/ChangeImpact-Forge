from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from git import Repo

from ..models import Repository

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CLONE_ROOT = PROJECT_ROOT / "data" / "clones"
EXCLUDED = {".git", ".venv", "venv", "env", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "build", "dist", "node_modules", "generated", "outputs", ".tox", ".nox", ".eggs"}


def open_local(path: str | Path) -> Repository:
    root = Path(path).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Repository path must be a directory")
    sha = None
    # Only query a Git repository rooted here, not a parent repository.
    if (root / ".git").is_dir() and not (root / ".git").is_symlink():
        try:
            result = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "HEAD"], capture_output=True, text=True, timeout=10, check=True)
            candidate = result.stdout.strip()
            if re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", candidate):
                sha = candidate.lower()
        except (OSError, subprocess.SubprocessError):
            pass
    return Repository(root.name, root, sha)


def clone_github(url: str) -> Repository:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() != "github.com" or parts.query or parts.fragment:
        raise ValueError("Expected an HTTPS GitHub repository URL")
    match = re.fullmatch(r"/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?", parts.path)
    if not match or any(x in {".", ".."} or x.startswith("-") for x in match.groups()):
        raise ValueError("Expected https://github.com/owner/repository")
    owner, name = match.groups()
    # Keep clone destinations inside the project and reject preexisting links.
    if CLONE_ROOT.is_symlink() or (PROJECT_ROOT / "data").is_symlink():
        raise ValueError("Clone workspace cannot be a symlink")
    CLONE_ROOT.mkdir(parents=True, exist_ok=True)
    destination = CLONE_ROOT / f"{owner}--{name}"
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Clone destination already exists: {destination}")
    env = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1",
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": os.devnull}
    Repo.clone_from(f"https://github.com/{owner}/{name}.git", destination, env=env)
    repository = open_local(destination)
    return Repository(name, repository.root, repository.commit_sha)


def discover_python(root: Path) -> list[Path]:
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Repository root must be a directory")
    found = []
    for base, dirs, files in os.walk(root, followlinks=False):
        parent = Path(base)
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED and not (parent / d).is_symlink() and not d.endswith(".egg-info"))
        for name in sorted(files):
            path = parent / name
            if name.endswith(".py") and not path.is_symlink() and path.resolve().is_relative_to(root):
                found.append(path.relative_to(root))
    return found


def read_source(root: Path, relative: str | Path, max_bytes: int = 1_000_000) -> str:
    """Read bounded Python source without intentionally traversing symlinks."""
    root = root.resolve(strict=True)
    path = Path(relative)
    if path.is_absolute() or not path.parts or ".." in path.parts or path.suffix != ".py":
        raise ValueError("Expected a repository-relative Python path")
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("Symlinks are not allowed")
    if not current.resolve(strict=True).is_relative_to(root):
        raise ValueError("Path escapes repository")
    with current.open("rb") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"Source exceeds {max_bytes} bytes")
    import io
    import tokenize
    encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    return data.decode(encoding)
