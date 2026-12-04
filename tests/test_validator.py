from pathlib import Path

import pytest

from generation.solution_generator import FileChange, build_unified_patch
from schemas import GeneratedTask
from validation.sandbox_runner import (
    SandboxConfig,
    SandboxError,
    SandboxRunner,
    _sanitized_env,
)
from validation.validator import ThreeStageValidator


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


def _local_validator() -> ThreeStageValidator:
    runner = SandboxRunner(SandboxConfig(prefer_docker=False, allow_local_fallback=True, timeout_seconds=30.0))
    return ThreeStageValidator(runner=runner, require_existing_tests=True)


def test_three_stage_validation_accepts_valid_task(tmp_path):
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

    report = _local_validator().validate(tmp_path, task)

    assert report.task.status == "accepted"
    assert report.task.validation.baseline == "passed"
    assert report.task.validation.reference_solution == "passed"
    assert report.task.validation.reverse_validation == "passed"
    assert report.task.validation.regressions == []
    assert report.task.validation.execution_time_seconds >= 0.0
    assert report.execution_mode == "local_trusted_fallback"
    assert report.disclosure is not None
    # Source repository must remain completely unmodified
    assert (tmp_path / "cart.py").read_text(encoding="utf-8") == originals["cart.py"]


def test_rejects_unhealthy_baseline(tmp_path):
    originals = _create_mini_repo(tmp_path, failing_baseline=True)
    task = _make_task(
        _valid_coupon_patch(originals),
        "from cart import Cart\n\ndef test_dummy():\n    assert Cart().total == 100.0\n",
    )

    report = _local_validator().validate(tmp_path, task)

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

    report = _local_validator().validate(tmp_path, task)

    assert report.task.status == "failed"
    assert report.task.validation.baseline == "passed"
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
                    "    return cart.total  # Ignores coupon_percent\n"
                ),
            )
        ],
    )
    task = _make_task(
        wrong_patch,
        "from cart import Cart\nfrom checkout import checkout\n\ndef test_coupon():\n    assert checkout(Cart(100.0), coupon_percent=10.0) == 90.0\n",
    )

    report = _local_validator().validate(tmp_path, task)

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

    report = _local_validator().validate(tmp_path, task)

    assert report.task.status == "failed"
    assert report.task.validation.baseline == "passed"
    assert report.task.validation.reference_solution == "passed"
    assert report.task.validation.reverse_validation == "failed"
    assert report.failed_stage == "reverse_validation"


def test_fails_stage3_on_syntax_or_missing_dependency_crash(tmp_path):
    originals = _create_mini_repo(tmp_path)
    # Reference patch adds a new symbol; top-level import passes Stage 2,
    # then triggers collection ImportError (exit_code=2) in Stage 3.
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

    report = _local_validator().validate(tmp_path, task)

    assert report.task.status == "failed"
    assert report.task.validation.reference_solution == "passed"
    assert report.task.validation.reverse_validation == "failed"
    assert report.failed_stage == "reverse_validation"


def test_reverse_validator_rejects_syntax_and_missing_dependency_errors():
    from validation.sandbox_runner import PytestRunResult
    from validation.validator import _is_behavioral_reverse_failure

    for exc_type in ("SyntaxError", "ModuleNotFoundError"):
        run = PytestRunResult(
            exit_code=1,
            stdout="",
            stderr="",
            timed_out=False,
            duration_seconds=0.1,
            execution_mode="local_trusted_fallback",
            failed_tests={"test_x::test_one"},
            failure_details={"test_x::test_one": (exc_type, "crash")},
        )
        ok, reason = _is_behavioral_reverse_failure(run)
        assert ok is False
        assert exc_type in reason


def test_sandbox_strips_secrets_and_rejects_traversal(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "FICTIONAL_PLACEHOLDER_NOT_A_REAL_KEY")
    env = _sanitized_env(tmp_path)
    assert "OPENAI_API_KEY" not in env

    _create_mini_repo(tmp_path)
    runner = SandboxRunner(SandboxConfig(prefer_docker=False, allow_local_fallback=True))
    bad_patch = "--- a/../outside.py\n+++ b/../outside.py\n@@ -1 +1 @@\n-a\n+b\n"
    with pytest.raises(SandboxError, match="Unsafe"):
        runner.run_pytest(tmp_path, patch_text=bad_patch)


def test_sandbox_raises_when_docker_required_and_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr("validation.sandbox_runner.docker_is_available", lambda: False)
    runner = SandboxRunner(SandboxConfig(prefer_docker=True, allow_local_fallback=False))
    with pytest.raises(SandboxError, match="Docker is required"):
        runner.run_pytest(tmp_path)
