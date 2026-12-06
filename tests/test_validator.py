import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from config import redact_secrets
from generation.solution_generator import FileChange, build_unified_patch
from schemas import GeneratedTask
from validation.sandbox_runner import (
    PytestRunResult,
    SandboxConfig,
    SandboxError,
    SandboxRunner,
    _copy_repo_to_workspace,
    _validate_patch_paths,
    apply_patch,
    parse_junit_xml,
)
from validation.validator import ThreeStageValidator


class _UnitTestHarnessRunner(SandboxRunner):
    """Test-only runner executing Pytest in a temp copy when Docker daemon is absent."""

    def run_pytest(
        self,
        repo_path: Path,
        *,
        patch_text: str | None = None,
        extra_files: dict[str, str] | None = None,
        test_targets: list[str] | None = None,
    ) -> PytestRunResult:
        with tempfile.TemporaryDirectory(prefix="cif_test_harness_") as temp_root:
            root = Path(temp_root)
            workspace = root / "repo"
            report_dir = root / "reports"
            report_dir.mkdir(parents=True, exist_ok=True)
            report_file = report_dir / "junit.xml"

            _copy_repo_to_workspace(repo_path, workspace)
            if patch_text:
                apply_patch(workspace, patch_text)
            if extra_files:
                for rel_path, content in extra_files.items():
                    target = workspace / rel_path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")

            env = {
                k: os.environ[k]
                for k in ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME")
                if k in os.environ
            }
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
            env["PYTHONPATH"] = str(workspace)
            basetemp = report_dir / "pytest_tmp"
            cmd = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                f"--rootdir={workspace}",
                f"--basetemp={basetemp}",
                f"--junitxml={report_file}",
                *(test_targets or []),
            ]
            start = time.monotonic()
            proc = subprocess.run(cmd, cwd=workspace, env=env, capture_output=True, text=True, timeout=30, check=False)
            duration = round(time.monotonic() - start, 3)
            passed, failed, errored, skipped, details = parse_junit_xml(report_file)
            return PytestRunResult(
                exit_code=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                timed_out=False,
                duration_seconds=duration,
                execution_mode="test_fixture",
                disclosure="Reviewed fixture test ran locally; not Docker verification.",
                passed_tests=passed,
                failed_tests=failed,
                error_tests=errored,
                skipped_tests=skipped,
                failure_details=details,
            )


def _create_mini_repo(repo_dir: Path, *, failing_baseline: bool = False) -> dict[str, str]:
    files = {
        "cart.py": (
            "class Cart:\n"
            "    def __init__(self, total: float = 100.0):\n"
            "        self.total = total\n"
        ),
        "checkout.py": (
            "from cart import Cart\n\n"
            "def checkout(cart: Cart) -> float:\n"
            "    return cart.total\n"
        ),
        "tests/test_existing.py": (
            "from cart import Cart\n"
            "from checkout import checkout\n\n"
            "def test_basic_checkout():\n"
            f"    assert checkout(Cart(50.0)) == {999.0 if failing_baseline else 50.0}\n"
        ),
    }
    for rel, content in files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return files


def _valid_coupon_patch(originals: dict[str, str]) -> str:
    return build_unified_patch(
        originals,
        [
            FileChange(
                path="cart.py",
                updated_content=(
                    "class Cart:\n"
                    "    def __init__(self, total: float = 100.0):\n"
                    "        self.total = total\n"
                    "        self.discount_rate = 0.0\n\n"
                    "    def apply_coupon(self, percent: float) -> None:\n"
                    "        if percent < 0 or percent > 100:\n"
                    "            raise ValueError('invalid coupon')\n"
                    "        self.discount_rate = percent / 100.0\n"
                ),
            ),
            FileChange(
                path="checkout.py",
                updated_content=(
                    "from cart import Cart\n\n"
                    "def checkout(cart: Cart, coupon_percent: float = 0.0) -> float:\n"
                    "    if coupon_percent:\n"
                    "        cart.apply_coupon(coupon_percent)\n"
                    "    return cart.total * (1.0 - cart.discount_rate)\n"
                ),
            ),
        ],
    )


def _make_task(patch: str, test_code: str) -> GeneratedTask:
    return GeneratedTask(
        task_id="task_001",
        title="Support coupon discounts",
        description="Apply percentage coupon across cart and checkout.",
        category="feature_addition",
        affected_files=["cart.py", "checkout.py"],
        acceptance_criteria=["10% coupon reduces total from 100.0 to 90.0"],
        reference_patch=patch,
        generated_tests=[test_code],
    )


def _harness_validator() -> ThreeStageValidator:
    return ThreeStageValidator(runner=_UnitTestHarnessRunner(), require_existing_tests=True)


def test_three_stage_validation_rejects_non_assertion_reverse_failure(tmp_path):
    originals = _create_mini_repo(tmp_path)
    patch = _valid_coupon_patch(originals)
    test_code = (
        "import pytest\n"
        "from cart import Cart\n"
        "from checkout import checkout\n\n"
        "def test_coupon_discount_applied():\n"
        "    assert checkout(Cart(100.0), coupon_percent=10.0) == 90.0\n\n"
        "def test_invalid_coupon_rejected():\n"
        "    with pytest.raises(ValueError):\n"
        "        checkout(Cart(100.0), coupon_percent=-5.0)\n"
    )
    task = _make_task(patch, test_code)

    report = _harness_validator().validate(tmp_path, task)

    assert report.task.status == "failed", report.failure_reason
    assert report.task.validation.baseline == "unverified"
    assert report.task.validation.reference_solution == "unverified"
    assert report.task.validation.reverse_validation == "failed"
    assert report.failed_stage == "reverse_validation"
    assert report.task.validation.regressions == []
    assert report.task.validation.execution_time_seconds >= 0.0
    assert (tmp_path / "cart.py").read_text(encoding="utf-8") == originals["cart.py"]


def test_rejects_unhealthy_baseline(tmp_path):
    originals = _create_mini_repo(tmp_path, failing_baseline=True)
    task = _make_task(
        _valid_coupon_patch(originals),
        "from cart import Cart\n\ndef test_dummy():\n    assert Cart().total == 100.0\n",
    )

    report = _harness_validator().validate(tmp_path, task)

    assert report.task.status == "rejected"
    assert report.task.validation.baseline == "failed"
    assert report.task.validation.reference_solution == "not_run"
    assert report.task.validation.reverse_validation == "not_run"
    assert report.failed_stage == "baseline"


def test_detects_regression_in_existing_tests(tmp_path):
    originals = _create_mini_repo(tmp_path)
    regressing_patch = build_unified_patch(
        originals,
        [
            FileChange(
                path="checkout.py",
                updated_content=(
                    "from cart import Cart\n\n"
                    "def checkout(cart: Cart, coupon_percent: float = 0.0) -> float:\n"
                    "    return 0.0  # Breaks existing checkout behavior\n"
                ),
            )
        ],
    )
    task = _make_task(
        regressing_patch,
        "from cart import Cart\nfrom checkout import checkout\n\ndef test_zero():\n    assert checkout(Cart(10.0)) == 0.0\n",
    )

    report = _harness_validator().validate(tmp_path, task)

    assert report.task.status == "failed"
    assert report.task.validation.baseline == "unverified"
    assert report.task.validation.reference_solution == "failed"
    assert report.failed_stage == "reference_solution"
    assert report.task.validation.regressions
    assert any("test_basic_checkout" in item for item in report.task.validation.regressions)


def test_fails_stage2_when_reference_solution_fails_generated_tests(tmp_path):
    originals = _create_mini_repo(tmp_path)
    wrong_patch = build_unified_patch(
        originals,
        [
            FileChange(
                path="checkout.py",
                updated_content=(
                    "from cart import Cart\n\n"
                    "def checkout(cart: Cart, coupon_percent: float = 0.0) -> float:\n"
                    "    return cart.total\n"
                ),
            )
        ],
    )
    task = _make_task(
        wrong_patch,
        "from cart import Cart\nfrom checkout import checkout\n\ndef test_coupon():\n    assert checkout(Cart(100.0), coupon_percent=10.0) == 90.0\n",
    )

    report = _harness_validator().validate(tmp_path, task)

    assert report.task.status == "failed"
    assert report.task.validation.reference_solution == "failed"
    assert report.task.validation.reverse_validation == "not_run"
    assert report.failed_stage == "reference_solution"


def test_fails_stage3_when_tests_pass_without_patch(tmp_path):
    originals = _create_mini_repo(tmp_path)
    task = _make_task(
        _valid_coupon_patch(originals),
        "from cart import Cart\nfrom checkout import checkout\n\ndef test_existing_only():\n    assert checkout(Cart(50.0)) == 50.0\n",
    )

    report = _harness_validator().validate(tmp_path, task)

    assert report.task.status == "failed"
    assert report.task.validation.baseline == "unverified"
    assert report.task.validation.reference_solution == "unverified"
    assert report.task.validation.reverse_validation == "failed"
    assert report.failed_stage == "reverse_validation"


def test_fails_stage3_on_syntax_or_missing_dependency_crash(tmp_path):
    originals = _create_mini_repo(tmp_path)
    patch = build_unified_patch(
        originals,
        [
            FileChange(
                path="cart.py",
                updated_content=(
                    originals["cart.py"]
                    + "\ndef apply_discount(total: float) -> float:\n    return total * 0.9\n"
                ),
            )
        ],
    )
    task = _make_task(
        patch,
        (
            "from cart import apply_discount\n\n"
            "def test_discount():\n"
            "    assert apply_discount(100.0) == 90.0\n"
        ),
    )

    report = _harness_validator().validate(tmp_path, task)

    assert report.task.status == "failed"
    assert report.task.validation.reference_solution == "unverified"
    assert report.task.validation.reverse_validation == "failed"
    assert report.failed_stage == "reverse_validation"


def test_reverse_validator_rejects_syntax_and_missing_dependency_errors():
    from validation.validator import _is_behavioral_reverse_failure

    for exc_type in ("SyntaxError", "ModuleNotFoundError"):
        run = PytestRunResult(
            exit_code=1,
            stdout="",
            stderr="",
            timed_out=False,
            duration_seconds=0.1,
            execution_mode="docker",
            failed_tests={"test_x::test_one"},
            failure_details={"test_x::test_one": (exc_type, "crash")},
        )
        ok, reason = _is_behavioral_reverse_failure(run)
        assert ok is False
        assert exc_type in reason


def test_docker_command_enforces_hardened_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "FICTIONAL_PLACEHOLDER_NOT_A_REAL_KEY")
    runner = SandboxRunner(SandboxConfig(memory_limit="256m", cpus_limit="0.5", pids_limit=64))
    cmd = runner.build_docker_command(tmp_path / "repo", tmp_path / "reports", test_targets=["tests/test_x.py"])

    assert "--network=none" in cmd
    assert "--user=65534:65534" in cmd
    assert "--cap-drop=ALL" in cmd
    assert "--security-opt=no-new-privileges" in cmd
    assert "--read-only" in cmd
    assert "--memory=256m" in cmd
    assert "--cpus=0.5" in cmd
    assert "--pids-limit=64" in cmd
    assert any(arg.endswith(":/workspace:ro") for arg in cmd)
    assert "OPENAI_API_KEY" not in " ".join(cmd)
    assert "GEMINI_API_KEY" not in " ".join(cmd)
    assert "FICTIONAL_PLACEHOLDER_NOT_A_REAL_KEY" not in " ".join(cmd)


def test_sandbox_rejects_patch_path_traversal():
    bad_patch = "--- a/../outside.py\n+++ b/../outside.py\n@@ -1 +1 @@\n-a\n+b\n"
    with pytest.raises(SandboxError, match="Unsafe"):
        _validate_patch_paths(bad_patch)


def test_unsafe_local_execution_is_disabled_when_docker_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr("validation.sandbox_runner.docker_is_available", lambda: False)
    runner = SandboxRunner()
    with pytest.raises(SandboxError, match="Direct host execution is disabled"):
        runner.run_pytest(tmp_path)


def test_redact_secrets_masks_api_keys():
    sample = "Error with sk-FICTIONAL_TEST_VALUE_123 and AQ.FICTIONAL_TEST_VALUE_123"
    cleaned = redact_secrets(sample)
    assert "sk-FICTIONAL_TEST_VALUE_123" not in cleaned
    assert "AQ.FICTIONAL_TEST_VALUE_123" not in cleaned
    assert "[REDACTED_KEY]" in cleaned
