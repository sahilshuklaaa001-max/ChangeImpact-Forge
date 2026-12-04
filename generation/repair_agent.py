"""Automatic bounded repair mechanism for failed reference implementations."""

from __future__ import annotations

import logging
from pathlib import Path

from generation.llm_client import LLMClient, LLMClientError
from generation.prompts import REPAIR_SYSTEM_PROMPT, build_repair_prompt
from generation.solution_generator import (
    ProposedSolution,
    SolutionGenerationError,
    SolutionGenerator,
    build_unified_patch,
    normalize_safe_relative_path,
)
from schemas import GeneratedTask, RepositoryAnalysisInput
from validation.validator import ThreeStageValidator, ValidationReport

logger = logging.getLogger(__name__)


class RepairAgent:
    """Attempts bounded automatic repairs when reference implementation validation fails."""

    def __init__(
        self,
        llm_client: LLMClient,
        validator: ThreeStageValidator,
        *,
        max_repair_attempts: int = 2,
    ) -> None:
        if max_repair_attempts < 0:
            raise ValueError("max_repair_attempts must be non-negative.")
        self._llm = llm_client
        self._validator = validator
        self.max_repair_attempts = max_repair_attempts

    def validate_and_repair(
        self,
        repo_path: str | Path,
        task: GeneratedTask,
        analysis: RepositoryAnalysisInput,
    ) -> ValidationReport:
        """Validate `task` and attempt up to `max_repair_attempts` implementation repairs."""
        report = self._validator.validate(repo_path, task)
        if report.task.status == "accepted":
            return report

        # Never weaken tests or attempt to patch around unhealthy repo baselines / Stage 3 test flaws.
        if report.failed_stage != "reference_solution" or self.max_repair_attempts == 0:
            rejected = report.task.model_copy(update={"status": "rejected"})
            return self._replace_task(report, rejected)

        file_map = {
            normalize_safe_relative_path(f.path): f.source_code
            for f in analysis.files
        }
        allowed_files = {
            normalize_safe_relative_path(p)
            for p in task.affected_files
        }

        current_report = report
        attempts_used = 0

        for attempt in range(1, self.max_repair_attempts + 1):
            attempts_used = attempt
            current_task = current_report.task
            logger.info(
                "Repair attempt %d/%d for task %s (failed_stage=%s).",
                attempt,
                self.max_repair_attempts,
                current_task.task_id,
                current_report.failed_stage,
            )

            user_prompt = build_repair_prompt(
                current_task,
                analysis,
                failed_stage=current_report.failed_stage or "reference_solution",
                failure_reason=current_report.failure_reason,
                failure_logs=current_report.failure_logs,
                regressions=current_task.validation.regressions,
            )

            try:
                proposal = self._llm.generate_structured(
                    system_prompt=REPAIR_SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    response_model=ProposedSolution,
                )
                validated_changes = SolutionGenerator._validate_changes(
                    proposal.changes,
                    allowed_files,
                    file_map,
                )
                repaired_patch = build_unified_patch(file_map, validated_changes)
            except (LLMClientError, SolutionGenerationError) as exc:
                logger.warning(
                    "Repair attempt %d for %s rejected before validation: %s",
                    attempt,
                    current_task.task_id,
                    exc,
                )
                current_report = ValidationReport(
                    task=current_task.model_copy(update={"repair_attempts": attempts_used}),
                    failed_stage=current_report.failed_stage,
                    failure_reason=f"Repair attempt {attempt} failed: {exc}",
                    failure_logs=current_report.failure_logs,
                    execution_mode=current_report.execution_mode,
                    disclosure=current_report.disclosure,
                    stage_results=current_report.stage_results,
                )
                continue

            repaired_task = current_task.model_copy(
                update={
                    "reference_patch": repaired_patch,
                    "repair_attempts": attempts_used,
                }
            )
            current_report = self._validator.validate(repo_path, repaired_task)
            current_report = self._replace_task(
                current_report,
                current_report.task.model_copy(update={"repair_attempts": attempts_used}),
            )

            if current_report.task.status == "accepted":
                return current_report

            if current_report.failed_stage != "reference_solution":
                break

        rejected_task = current_report.task.model_copy(
            update={"status": "rejected", "repair_attempts": attempts_used}
        )
        return self._replace_task(current_report, rejected_task)

    @staticmethod
    def _replace_task(report: ValidationReport, updated_task: GeneratedTask) -> ValidationReport:
        return ValidationReport(
            task=updated_task,
            failed_stage=report.failed_stage,
            failure_reason=report.failure_reason,
            failure_logs=report.failure_logs,
            execution_mode=report.execution_mode,
            disclosure=report.disclosure,
            stage_results=report.stage_results,
        )
