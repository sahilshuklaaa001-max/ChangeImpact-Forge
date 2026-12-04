"""Regression detection comparing baseline and post-patch test runs."""

from __future__ import annotations

from dataclasses import dataclass, field

from validation.sandbox_runner import PytestRunResult


@dataclass(frozen=True)
class RegressionReport:
    """Summary of existing-test regressions introduced by a patch."""

    has_regressions: bool
    regressed_tests: list[str] = field(default_factory=list)
    details: str = ""


def detect_regressions(
    baseline: PytestRunResult,
    post_patch_existing: PytestRunResult,
) -> RegressionReport:
    """Compare baseline passing tests against post-patch existing test results."""
    regressed: list[str] = []

    broken_after_patch = post_patch_existing.failed_tests | post_patch_existing.error_tests
    for test_id in sorted(baseline.passed_tests & broken_after_patch):
        regressed.append(test_id)

    accounted_for = (
        post_patch_existing.passed_tests
        | post_patch_existing.failed_tests
        | post_patch_existing.error_tests
        | post_patch_existing.skipped_tests
    )
    for test_id in sorted(baseline.passed_tests - accounted_for):
        regressed.append(f"{test_id} (missing_after_patch)")

    if post_patch_existing.timed_out:
        regressed.append("existing_test_suite_timeout")
    elif post_patch_existing.exit_code not in (0, 5) and not regressed:
        regressed.append("existing_test_suite_execution_error")

    if not regressed:
        return RegressionReport(has_regressions=False, regressed_tests=[], details="")

    details = (
        post_patch_existing.stderr.strip()
        or post_patch_existing.stdout.strip()
        or f"Regressed tests: {', '.join(regressed)}"
    )
    return RegressionReport(
        has_regressions=True,
        regressed_tests=regressed,
        details=details,
    )
