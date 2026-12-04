"""Map analysis without disclosing source; source reads are explicit and bounded."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import io
import os
from pathlib import Path, PureWindowsPath
import stat
import tokenize
from typing import Literal

from changeimpact_forge.intelligence import scores
from changeimpact_forge.models import Analysis
from .contracts import IntegrationRequest, VERSION


@dataclass(frozen=True)
class SourcePolicy:
    max_file_bytes: int = 20_000
    max_total_bytes: int = 100_000

    def __post_init__(self):
        if not 1 <= self.max_file_bytes <= 1_000_000 or not 1 <= self.max_total_bytes <= 1_000_000:
            raise ValueError("Source limits must be between 1 and 1,000,000 bytes")


@dataclass(frozen=True)
class SourceRead:
    status: Literal["complete", "empty", "truncated", "unavailable", "changed"]
    content: str | None = field(default=None, repr=False)
    reason: str | None = None


def _valid_relative_python_path(path: str) -> bool:
    posix_path = Path(path)
    windows_path = PureWindowsPath(path)
    return bool(path) and not (posix_path.is_absolute() or windows_path.is_absolute() or windows_path.drive or windows_path.root or
                               ".." in posix_path.parts or ".." in windows_path.parts or "\\" in path or posix_path.suffix != ".py")


class SourceReader:
    """Per-request budget; content is untrusted and never included in reports by default."""
    def __init__(self, analysis: Analysis, policy: SourcePolicy = SourcePolicy()):
        self.analysis = analysis
        self.policy = policy
        self.used_bytes = 0

    def read(self, module_id: str) -> SourceRead:
        module = self.analysis.modules.get(module_id)
        if module is None:
            return SourceRead("unavailable", reason="unknown_module")
        path = module.path
        if not _valid_relative_python_path(path):
            return SourceRead("unavailable", reason="invalid_path")
        if not module.source_sha256:
            return SourceRead("unavailable", reason="snapshot_missing")
        remaining = max(0, self.policy.max_total_bytes - self.used_bytes)
        limit = min(self.policy.max_file_bytes, remaining)
        try:
            root = self.analysis.repository.root.resolve(strict=True)
            current = root
            for part in Path(path).parts:
                current = current / part
                if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
                    return SourceRead("unavailable", reason="read_failed")
            if not current.resolve(strict=True).is_relative_to(root):
                return SourceRead("unavailable", reason="read_failed")
            with current.open("rb", buffering=0) as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode):
                    return SourceRead("unavailable", reason="read_failed")
                if before.st_size > limit:
                    reason = "total_budget_exhausted" if not remaining else "byte_limit_exceeded"
                    return SourceRead("truncated", reason=reason)
                raw = stream.read(before.st_size)
                self.used_bytes += len(raw)
                after = os.fstat(stream.fileno())
            if len(raw) != before.st_size or before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
                return SourceRead("changed", reason="snapshot_mismatch")
            encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
            source = raw.decode(encoding)
        except (OSError, UnicodeError, ValueError, LookupError, SyntaxError):
            return SourceRead("unavailable", reason="read_failed")
        if hashlib.sha256(source.encode("utf-8")).hexdigest() != module.source_sha256:
            return SourceRead("changed", reason="snapshot_mismatch")
        if len(source.encode("utf-8")) > limit:
            return SourceRead("truncated", reason="decoded_byte_limit_exceeded")
        return SourceRead("complete" if raw else "empty", content=source)


def prepare_request(analysis: Analysis, selected_candidate: str) -> IntegrationRequest:
    candidates = analysis.candidates
    if selected_candidate not in {candidate.module for candidate in candidates}:
        raise ValueError("Select a ranked impact candidate from this analysis")
    if any(not _valid_relative_python_path(module.path) for module in analysis.modules.values()):
        raise ValueError("Analysis contains an invalid repository-relative Python path")
    metric = scores(analysis.graph, analysis.modules)
    modules = tuple({"id": module.id, "path": module.path,
                     "functions": [{"name": s.name, "kind": s.kind, "line": s.line} for s in module.symbols if s.kind != "class"],
                     "classes": [{"name": s.name, "line": s.line, "methods": [{"name": method.name, "kind": method.kind, "line": method.line} for method in s.methods]} for s in module.symbols if s.kind == "class"]} for module in sorted(analysis.modules.values(), key=lambda m: m.id))
    dependencies = tuple({"from": a, "to": b, "evidence": [{"line": e["line"]} for e in data.get("evidence", []) if type(e.get("line")) is int]}
                         for a, b, data in sorted(analysis.graph.edges(data=True)))
    ranked = tuple({**asdict(candidate), "explanation": [f"{len(candidate.direct_dependents)} direct dependents", f"{len(candidate.transitive_dependents)} indirect dependents"], "rank": index, "scores": metric[candidate.module]}
                   for index, candidate in enumerate(candidates, 1))
    issue_kinds = {"external_or_unresolved", "unresolved_internal", "unresolved_symbol_or_submodule", "ambiguous", "invalid_relative"}
    issues = tuple({"kind": item.get("kind") if item.get("kind") in issue_kinds else "other",
                    "source": item.get("source") if item.get("source") in analysis.modules else None,
                    "line": item.get("line") if type(item.get("line")) is int else None} for item in analysis.unresolved_imports)
    warning_types = ("SyntaxError", "UnicodeError", "OSError", "ValueError", "LookupError")
    warnings = tuple(next((kind for kind in warning_types if f": {kind}:" in warning), "analysis_warning") for warning in analysis.warnings)
    return IntegrationRequest(VERSION, {"name": analysis.repository.name, "commit_sha": analysis.repository.commit_sha,
                                       "language": "Python"}, modules, dependencies, ranked, selected_candidate,
                              issues, warnings)
