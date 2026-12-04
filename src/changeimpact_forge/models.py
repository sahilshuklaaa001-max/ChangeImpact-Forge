"""Internal models, not a finalized external integration schema."""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Repository:
    name: str
    root: Path
    commit_sha: str | None


@dataclass(frozen=True)
class Symbol:
    name: str
    kind: str
    line: int
    signature: str | None = None
    methods: tuple["Symbol", ...] = ()


@dataclass(frozen=True)
class Import:
    module: str | None
    names: tuple[str, ...]
    level: int
    line: int
    statement: str
    is_from: bool


@dataclass(frozen=True)
class Module:
    id: str
    path: str
    is_package: bool
    docstring: str | None
    line_count: int
    symbols: tuple[Symbol, ...]
    imports: tuple[Import, ...]
    cyclomatic_complexity: int = 0
    source_sha256: str | None = None


@dataclass(frozen=True)
class Impact:
    module: str
    direct_dependents: tuple[str, ...]
    transitive_dependents: tuple[str, ...]
    potentially_affected: tuple[str, ...]
    distances: dict[str, int]
    circular_with: tuple[str, ...]
    ranking_score: float = 0.0
    explanation: tuple[str, ...] = ()


@dataclass
class Analysis:
    repository: Repository
    modules: dict[str, Module]
    graph: object
    candidates: list[Impact]
    warnings: list[str] = field(default_factory=list)
    unresolved_imports: list[dict] = field(default_factory=list)
    total_python_files: int = 0
