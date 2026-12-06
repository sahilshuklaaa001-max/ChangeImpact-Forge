"""Three-stage validation engine for generated coding challenges."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from config import redact_secrets
from schemas import GeneratedTask, StageStatus, TaskStatus, ValidationSummary
from validation.regression_checker import detect_regressions
from validation.sandbox_runner import ExecutionMode, PytestRunResult, SandboxError, SandboxRunner

GENERATED_TEST_FILENAME = "test_changeimpact_generated.py"

@dataclass
class ValidationReport:
    """Detailed validation output including stage logs for repair and reporting."""

    task: GeneratedTask
    failed_stage: str | None = None
    failure_reason: str = ""
    failure_logs: str = ""
    execution_mode: ExecutionMode | None = None
    disclosure: str | None = None
    stage_results: dict[str, PytestRunResult] = field(default_factory=dict)


def _format_run_logs(result: PytestRunResult) -> str:
    parts = [f"exit_code={result.exit_code}", f"timed_out={result.timed_out}"]
    if result.stdout.strip():
        parts.append(f"STDOUT:\n{redact_secrets(result.stdout.strip())}")
    if result.stderr.strip():
        parts.append(f"STDERR:\n{redact_secrets(result.stderr.strip())}")
    return "\n".join(parts)


def _is_behavioral_reverse_failure(result: PytestRunResult, reference_passed: set[str] | None = None) -> tuple[bool, str]:
    """Verify reverse validation failed due to expected test assertions, not crashes."""
    if result.timed_out:
        return False, "Reverse validation timed out."
    if result.exit_code == 0:
        return False, "Generated tests passed even without the reference implementation."
    if result.exit_code != 1:
        return (
            False,
            f"Reverse validation exited with non-behavioral status {result.exit_code} "
            "(collection, syntax, or environment error).",
        )
    if result.error_tests:
        err_types = [result.failure_details.get(t, ("Error", ""))[0] for t in sorted(result.error_tests)]
        return False, f"Reverse validation encountered test errors ({', '.join(err_types)})."
    if not result.failed_tests:
        return False, "Reverse validation reported zero failed test cases."

    for test_id in sorted(result.failed_tests):
        err_type, _ = result.failure_details.get(test_id, ("Unknown", ""))
        if err_type != "AssertionError":
            return (
                False,
                f"Reverse validation failed due to {err_type} in {test_id}, "
                "which is not a behavioral feature failure.",
            )

    if not reference_passed or not result.failed_tests <= reference_passed:
        return False, "Reverse failures must be generated tests that passed with the reference."

    return True, ""


class ThreeStageValidator:
    """Executes baseline, reference-solution, and reverse validation."""

    def __init__(
        self,
        runner: SandboxRunner | None = None,
        *,
        require_existing_tests: bool = True,
    ) -> None:
        self.runner = runner or SandboxRunner()
        self.require_existing_tests = require_existing_tests

    def validate(self, repo_path: str | Path, task: GeneratedTask) -> ValidationReport:
        """Run all three validation stages in isolated workspaces."""
        repo = Path(repo_path)
        total_time = 0.0
        stage_results: dict[str, PytestRunResult] = {}

        # Stage 1: Baseline Validation
        baseline_result = self.runner.run_pytest(repo)
        stage_results["baseline"] = baseline_result
        total_time += baseline_result.duration_seconds
        mode = baseline_result.execution_mode
        disclosure = baseline_result.disclosure

        baseline_healthy = self._is_baseline_healthy(baseline_result)
        if not baseline_healthy:
            reason = self._baseline_failure_reason(baseline_result)
            return self._build_report(
                task=task,
                baseline="failed",
                reference_solution="not_run",
                reverse_validation="not_run",
                regressions=None,
                execution_time=total_time,
                status="rejected",
                failed_stage="baseline",
                failure_reason=reason,
                failure_logs=_format_run_logs(baseline_result),
                execution_mode=mode,
                disclosure=disclosure,
                stage_results=stage_results,
            )

        if not task.reference_patch.strip():
            return self._build_report(
                task=task,
                baseline="passed",
                reference_solution="failed",
                reverse_validation="not_run",
                regressions=None,
                execution_time=total_time,
                status="failed",
                failed_stage="reference_solution",
                failure_reason="Reference patch is empty.",
                failure_logs="",
                execution_mode=mode,
                disclosure=disclosure,
                stage_results=stage_results,
            )

        if not task.generated_tests or not "\n".join(task.generated_tests).strip():
            return self._build_report(
                task=task,
                baseline="passed",
                reference_solution="failed",
                reverse_validation="not_run",
                regressions=None,
                execution_time=total_time,
                status="failed",
                failed_stage="reference_solution",
                failure_reason="Generated tests are missing.",
                failure_logs="",
                execution_mode=mode,
                disclosure=disclosure,
                stage_results=stage_results,
            )

        generated_test_code = "\n\n".join(task.generated_tests)
        generated_test_path = self._choose_generated_test_path(repo)

        # Stage 2a: Existing tests with reference patch applied (regression detection)
        regressions_list: list[str] = []
        if baseline_result.exit_code == 0:
            try:
                existing_post_patch = self.runner.run_pytest(
                    repo,
                    patch_text=task.reference_patch,
                )
            except SandboxError as exc:
                return self._build_report(
                    task=task,
                    baseline="passed",
                    reference_solution="failed",
                    reverse_validation="not_run",
                    regressions=None,
                    execution_time=total_time,
                    status="failed",
                    failed_stage="reference_solution",
                    failure_reason=f"Reference patch failed to apply cleanly: {exc}",
                    failure_logs=str(exc),
                    execution_mode=mode,
                    disclosure=disclosure,
                    stage_results=stage_results,
                )

            stage_results["reference_existing"] = existing_post_patch
            total_time += existing_post_patch.duration_seconds
            regression_report = detect_regressions(baseline_result, existing_post_patch)
            if regression_report.has_regressions:
                regressions_list = regression_report.regressed_tests
                return self._build_report(
                    task=task,
                    baseline="passed",
                    reference_solution="failed",
                    reverse_validation="not_run",
                    regressions=regressions_list,
                    execution_time=total_time,
                    status="failed",
                    failed_stage="reference_solution",
                    failure_reason=f"Regressions detected in existing tests: {', '.join(regressions_list)}",
                    failure_logs=_format_run_logs(existing_post_patch),
                    execution_mode=mode,
                    disclosure=disclosure,
                    stage_results=stage_results,
                )

        # Stage 2b: Generated tests with reference patch applied
        try:
            ref_generated = self.runner.run_pytest(
                repo,
                patch_text=task.reference_patch,
                extra_files={generated_test_path: generated_test_code},
                test_targets=[generated_test_path],
            )
        except SandboxError as exc:
            return self._build_report(
                task=task,
                baseline="passed",
                reference_solution="failed",
                reverse_validation="not_run",
                regressions=regressions_list,
                execution_time=total_time,
                status="failed",
                failed_stage="reference_solution",
                failure_reason=f"Reference patch failed during generated test run: {exc}",
                failure_logs=str(exc),
                execution_mode=mode,
                disclosure=disclosure,
                stage_results=stage_results,
            )

        stage_results["reference_generated"] = ref_generated
        total_time += ref_generated.duration_seconds

        if (
            ref_generated.timed_out
            or ref_generated.exit_code != 0
            or ref_generated.failed_tests
            or ref_generated.error_tests
            or not ref_generated.passed_tests
        ):
            reason = (
                "Reference solution timed out on generated tests."
                if ref_generated.timed_out
                else f"Generated tests failed with reference solution (exit_code={ref_generated.exit_code})."
            )
            return self._build_report(
                task=task,
                baseline="passed",
                reference_solution="failed",
                reverse_validation="not_run",
                regressions=regressions_list,
                execution_time=total_time,
                status="failed",
                failed_stage="reference_solution",
                failure_reason=reason,
                failure_logs=_format_run_logs(ref_generated),
                execution_mode=mode,
                disclosure=disclosure,
                stage_results=stage_results,
            )

        # Stage 3: Reverse Validation (no reference patch, generated tests must fail behaviorally)
        reverse_result = self.runner.run_pytest(
            repo,
            patch_text=None,
            extra_files={generated_test_path: generated_test_code},
            test_targets=[generated_test_path],
        )
        stage_results["reverse_validation"] = reverse_result
        total_time += reverse_result.duration_seconds

        reverse_ok, reverse_reason = _is_behavioral_reverse_failure(reverse_result, ref_generated.passed_tests)
        if not reverse_ok:
            return self._build_report(
                task=task,
                baseline="passed",
                reference_solution="passed",
                reverse_validation="failed",
                regressions=regressions_list,
                execution_time=total_time,
                status="failed",
                failed_stage="reverse_validation",
                failure_reason=reverse_reason,
                failure_logs=_format_run_logs(reverse_result),
                execution_mode=mode,
                disclosure=disclosure,
                stage_results=stage_results,
            )

        # Pytest runs in the same container as untrusted code. Its output and
        # JUnit file cannot independently attest their own correctness.
        return self._build_report(
            task=task,
            baseline="passed",
            reference_solution="passed",
            reverse_validation="passed",
            regressions=regressions_list,
            execution_time=total_time,
            status="rejected",
            failed_stage="report_integrity",
            failure_reason="Test reports are untrusted observations; independent validation is unavailable.",
            failure_logs="",
            execution_mode=mode,
            disclosure=disclosure,
            stage_results=stage_results,
        )

    def _is_baseline_healthy(self, result: PytestRunResult) -> bool:
        if result.timed_out or result.failed_tests or result.error_tests:
            return False
        if result.exit_code == 0:
            return bool(result.passed_tests)
        if result.exit_code == 5 and not self.require_existing_tests:
            return True
        return False

    def _baseline_failure_reason(self, result: PytestRunResult) -> str:
        if result.timed_out:
            return "Baseline test suite timed out."
        if result.exit_code == 5:
            return "Repository has no existing Pytest tests (unhealthy/empty baseline)."
        if result.exit_code == 0 and not result.passed_tests:
            return "Baseline has no passing tests (all skipped or report missing)."
        return f"Existing repository tests failed at baseline (exit_code={result.exit_code})."

    @staticmethod
    def _choose_generated_test_path(repo: Path) -> str:
        parent = Path("tests") if (repo / "tests").is_dir() else Path()
        candidate = parent / GENERATED_TEST_FILENAME
        index = 1
        while (repo / candidate).exists() or (repo / candidate).is_symlink():
            candidate = parent / f"test_changeimpact_generated_{index}.py"
            index += 1
        return candidate.as_posix()

    @staticmethod
    def _build_report(
        *,
        task: GeneratedTask,
        baseline: StageStatus,
        reference_solution: StageStatus,
        reverse_validation: StageStatus,
        regressions: list[str] | None,
        execution_time: float,
        status: TaskStatus,
        failed_stage: str | None,
        failure_reason: str,
        failure_logs: str,
        execution_mode: ExecutionMode | None,
        disclosure: str | None,
        stage_results: dict[str, PytestRunResult],
    ) -> ValidationReport:
        summary = ValidationSummary(
            baseline="unverified" if baseline == "passed" else baseline,
            reference_solution="unverified" if reference_solution == "passed" else reference_solution,
            reverse_validation="unverified" if reverse_validation == "passed" else reverse_validation,
            regressions=regressions,
            execution_time_seconds=round(execution_time, 3),
        )
        updated_task = task.model_copy(update={"validation": summary, "status": status})
        return ValidationReport(
            task=updated_task,
            failed_stage=failed_stage,
            failure_reason=redact_secrets(failure_reason),
            failure_logs=redact_secrets(failure_logs),
            execution_mode=execution_mode,
            disclosure="Test reports are untrusted observations; no stage is independently verified.",
            stage_results=stage_results,
        )
