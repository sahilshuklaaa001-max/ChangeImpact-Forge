import shutil
import subprocess
from pathlib import Path

import pytest

from generation.solution_generator import (
    FileChange,
    ProposedSolution,
    SolutionGenerationError,
    SolutionGenerator,
)
from schemas import AnalyzedFile, GeneratedTask, RepositoryAnalysisInput


class _StubLLMClient:
    def __init__(self, proposal: ProposedSolution):
        self.proposal = proposal
        self.calls = []

    def generate_structured(self, system_prompt, user_prompt, response_model, **kwargs):
        self.calls.append((system_prompt, user_prompt, response_model))
        return self.proposal


def _sample_analysis() -> RepositoryAnalysisInput:
    return RepositoryAnalysisInput(
        repository_name="shopping-app",
        repository_path="/mock/shopping-app",
        commit_sha="abc123",
        files=[
            AnalyzedFile(
                path="cart.py",
                source_code=(
                    "class Cart:\n"
                    "    def __init__(self):\n"
                    "        self.total = 100.0\n"
                ),
            ),
            AnalyzedFile(
                path="checkout.py",
                source_code=(
                    "from cart import Cart\n\n"
                    "def checkout(cart: Cart) -> float:\n"
                    "    return cart.total\n"
                ),
            ),
            AnalyzedFile(
                path="unrelated.py",
                source_code="def helper():\n    return 1\n",
            ),
        ],
        dependencies={"checkout.py": ["cart.py"]},
    )


def _sample_task() -> GeneratedTask:
    return GeneratedTask(
        task_id="task_001",
        title="Support percentage coupon discount in cart and checkout",
        description="Add apply_coupon(percent) on Cart and pass coupon to checkout.",
        category="feature_addition",
        affected_files=["cart.py", "checkout.py"],
        acceptance_criteria=["Applying 10% coupon reduces checkout total from 100.0 to 90.0"],
    )


def test_optional_source_limit_exposes_complete_short_file_to_model():
    analysis = _sample_analysis()
    analysis.files[0].source_code += '# filler\n' * 1000 + '# PILOT_CONTEXT_END\n'
    proposal = ProposedSolution(changes=[FileChange(path='cart.py', updated_content='x = 1\n')])
    client = _StubLLMClient(proposal)
    SolutionGenerator(client).generate_solution(_sample_task(), analysis, max_source_chars_per_file=16000)
    assert 'PILOT_CONTEXT_END' in client.calls[0][1]
    with pytest.raises(SolutionGenerationError, match='Source context limit'):
        SolutionGenerator(client).generate_solution(_sample_task(), analysis, max_source_chars_per_file=16001)


def test_generates_git_applicable_and_reversible_patch(tmp_path):
    analysis = _sample_analysis()
    task = _sample_task()

    for f in analysis.files:
        (tmp_path / f.path).write_text(f.source_code, encoding="utf-8")

    proposal = ProposedSolution(
        summary="Add coupon discount calculation across Cart and checkout.",
        changes=[
            FileChange(
                path="cart.py",
                updated_content=(
                    "class Cart:\n"
                    "    def __init__(self):\n"
                    "        self.total = 100.0\n"
                    "        self.discount = 0.0\n\n"
                    "    def apply_coupon(self, percent: float) -> None:\n"
                    "        self.discount = percent / 100.0\n"
                ),
            ),
            FileChange(
                path="checkout.py",
                updated_content=(
                    "from cart import Cart\n\n"
                    "def checkout(cart: Cart, coupon_percent: float = 0.0) -> float:\n"
                    "    if coupon_percent:\n"
                    "        cart.apply_coupon(coupon_percent)\n"
                    "    return cart.total * (1.0 - cart.discount)\n"
                ),
            ),
        ],
    )

    generator = SolutionGenerator(_StubLLMClient(proposal))
    updated_task = generator.generate_solution(task, analysis)

    assert task.reference_patch == ""
    assert "diff --git a/cart.py b/cart.py" in updated_task.reference_patch
    assert "diff --git a/checkout.py b/checkout.py" in updated_task.reference_patch

    patch_file = tmp_path / "reference.patch"
    patch_file.write_text(updated_task.reference_patch, encoding="utf-8")

    git_exe = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
    subprocess.run([git_exe, "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run([git_exe, "apply", "--check", str(patch_file)], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run([git_exe, "apply", str(patch_file)], cwd=tmp_path, check=True, capture_output=True)
    assert "apply_coupon" in (tmp_path / "cart.py").read_text(encoding="utf-8")

    subprocess.run([git_exe, "apply", "-R", str(patch_file)], cwd=tmp_path, check=True, capture_output=True)
    assert "apply_coupon" not in (tmp_path / "cart.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("bad_path", ["tests/test_cart.py", "test_checkout.py", "pkg/cart_test.py"])
def test_rejects_modifying_test_files(bad_path):
    analysis = _sample_analysis()
    task = _sample_task()
    proposal = ProposedSolution(
        changes=[FileChange(path=bad_path, updated_content="def test_fake(): assert True\n")]
    )
    generator = SolutionGenerator(_StubLLMClient(proposal))

    with pytest.raises(SolutionGenerationError, match="test files"):
        generator.generate_solution(task, analysis)


@pytest.mark.parametrize("bad_path", ["../outside.py", "/etc/passwd", "C:\\evil.py"])
def test_rejects_unsafe_paths(bad_path):
    analysis = _sample_analysis()
    task = _sample_task()
    proposal = ProposedSolution(
        changes=[FileChange(path=bad_path, updated_content="x = 1\n")]
    )
    generator = SolutionGenerator(_StubLLMClient(proposal))

    with pytest.raises(SolutionGenerationError):
        generator.generate_solution(task, analysis)


def test_rejects_unrelated_non_target_files():
    analysis = _sample_analysis()
    task = _sample_task()
    proposal = ProposedSolution(
        changes=[FileChange(path="unrelated.py", updated_content="def helper():\n    return 2\n")]
    )
    generator = SolutionGenerator(_StubLLMClient(proposal))

    with pytest.raises(SolutionGenerationError, match="non-target file"):
        generator.generate_solution(task, analysis)


def test_rejects_invalid_python_syntax():
    analysis = _sample_analysis()
    task = _sample_task()
    proposal = ProposedSolution(
        changes=[FileChange(path="cart.py", updated_content="def broken(:\n")]
    )
    generator = SolutionGenerator(_StubLLMClient(proposal))

    with pytest.raises(SolutionGenerationError, match="invalid syntax"):
        generator.generate_solution(task, analysis)


def test_rejects_noop_patch():
    analysis = _sample_analysis()
    task = _sample_task()
    proposal = ProposedSolution(
        changes=[FileChange(path="cart.py", updated_content=analysis.files[0].source_code)]
    )
    generator = SolutionGenerator(_StubLLMClient(proposal))

    with pytest.raises(SolutionGenerationError, match="no actual file changes"):
        generator.generate_solution(task, analysis)
