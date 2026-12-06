"""Versioned internal contracts; not an agreed external backend API."""
from dataclasses import dataclass, field
from typing import Literal

VERSION = "0.1-draft"
Stage = Literal["preparation", "generation", "baseline", "reference", "reverse", "repair", "export"]
Status = Literal["not_run", "running", "passed", "failed", "skipped"]


@dataclass(frozen=True)
class IntegrationRequest:
    schema_version: str
    repository: dict
    modules: tuple[dict, ...]
    dependencies: tuple[dict, ...]
    candidates: tuple[dict, ...]
    selected_candidate: str
    unresolved_imports: tuple[dict, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class ProgressEvent:
    sequence: int
    stage: Stage
    status: Status
    message: str
    simulated: bool
    attempt: int | None = None


@dataclass(frozen=True)
class IntegrationResult:
    schema_version: str
    status: Literal["not_run", "completed", "failed", "cancelled"]
    simulated: bool
    events: tuple[ProgressEvent, ...] = ()
    validation: dict[str, Status] = field(default_factory=lambda: {"baseline": "not_run", "reference": "not_run", "reverse": "not_run"})
    repair_attempts: int = 0
    task_status: str = "not_run"
    export_status: str = "not_run"
    error: str | None = None
