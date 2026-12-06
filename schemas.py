"""Provisional shared data contracts for ChangeImpact Forge.

These Pydantic schemas represent the proposed Section 6 integration boundary
between the repository intelligence engine and the AI task/validation engine.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

TaskCategory = Literal[
    "feature_addition",
    "bug_fix",
    "api_evolution",
    "data_consistency",
    "refactoring",
    "error_handling",
]

StageStatus = Literal["not_run", "passed", "failed", "skipped", "unverified"]
TaskStatus = Literal["pending", "validating", "accepted", "rejected", "failed"]


class AnalyzedFile(BaseModel):
    """Source metadata and code for a single repository file."""

    path: str
    functions: list[str] = Field(default_factory=list)
    classes: list[str] = Field(default_factory=list)
    imports: list[str] = Field(default_factory=list)
    source_code: str = ""


class ImpactCandidate(BaseModel):
    """A target file and the modules potentially affected by changing it."""

    target_file: str
    potentially_affected_files: list[str] = Field(default_factory=list)


class RepositoryAnalysisInput(BaseModel):
    """Provisional input contract produced by the repository analyzer."""

    repository_name: str
    repository_path: str
    commit_sha: str | None = None
    language: str = "Python"
    files: list[AnalyzedFile] = Field(default_factory=list)
    dependencies: dict[str, list[str]] = Field(default_factory=dict)
    impact_candidates: list[ImpactCandidate] = Field(default_factory=list)


class ValidationSummary(BaseModel):
    """Outcome of the three-stage validation pipeline."""

    baseline: StageStatus = "not_run"
    reference_solution: StageStatus = "not_run"
    reverse_validation: StageStatus = "not_run"
    regressions: list[str] | None = None
    execution_time_seconds: float | None = None


class GeneratedTask(BaseModel):
    """Provisional output contract produced by the AI generation and validation engine."""

    task_id: str
    title: str
    description: str
    category: TaskCategory
    affected_files: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    reference_patch: str = ""
    generated_tests: list[str] = Field(default_factory=list)
    validation: ValidationSummary = Field(default_factory=ValidationSummary)
    repair_attempts: int = 0
    status: TaskStatus = "pending"


class ProgressEvent(BaseModel):
    """Structured real-time progress event suitable for SSE or WebSocket streaming."""

    stage: str
    status: Literal["started", "in_progress", "completed", "failed"]
    message: str
    progress_percent: int = Field(ge=0, le=100)
    task_id: str | None = None
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_sse(self) -> str:
        """Format this event as a Server-Sent Events (SSE) data frame."""
        return f"data: {self.model_dump_json()}\n\n"
