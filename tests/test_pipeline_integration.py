import json
import shutil
import subprocess
from pathlib import Path

from main import analysis_to_input, main, run_pipeline
from changeimpact_forge import analyze_repository
from generation.solution_generator import FileChange, ProposedSolution
from generation.task_generator import ProposedTask, TaskGenerationBatch
from generation.test_generator import ProposedTestSuite
from schemas import ProgressEvent
from tests.test_validator import _UnitTestHarnessRunner


class _EndToEndStubLLM:
    def __init__(self, responses: list):
        self._responses = list(responses)
        self.calls = []

    def generate_structured(self, system_prompt, user_prompt, response_model, **kwargs):
        self.calls.append((response_model.__name__, user_prompt))
        return self._responses.pop(0)


def _create_git_repo(repo_dir: Path) -> None:
    files = {
        "shop_app/__init__.py": "",
        "shop_app/cart.py": (
            "class Cart:\n"
            "    def __init__(self, total: float = 100.0):\n"
            "        self.total = total\n"
        ),
        "shop_app/checkout.py": (
            "from shop_app.cart import Cart\n\n"
            "def checkout(cart: Cart) -> float:\n"
            "    return cart.total\n"
        ),
        "tests/test_shop.py": (
            "from shop_app.cart import Cart\n"
            "from shop_app.checkout import checkout\n\n"
            "def test_existing_checkout():\n"
            "    assert checkout(Cart(50.0)) == 50.0\n"
        ),
    }
    for rel, content in files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    git_exe = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
    subprocess.run([git_exe, "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run([git_exe, "config", "user.name", "Test User"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run([git_exe, "config", "user.email", "test@example.com"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run([git_exe, "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run([git_exe, "commit", "-m", "initial commit"], cwd=repo_dir, check=True, capture_output=True)


def _stub_responses() -> list:
    task_batch = TaskGenerationBatch(
        tasks=[
            ProposedTask(
                title="Add coupon discount across cart and checkout",
                description="Add apply_coupon(percent) to Cart and apply optional coupon_percent in checkout.",
                category="feature_addition",
                affected_files=["shop_app/cart.py", "shop_app/checkout.py"],
                acceptance_criteria=[
                    "Applying 10% coupon reduces total from 100.0 to 90.0",
                    "Negative coupon raises ValueError",
                ],
            )
        ]
    )
    broken_solution = ProposedSolution(
        summary="Initial attempt forgets discount calculation",
        changes=[
            FileChange(
                path="shop_app/checkout.py",
                updated_content=(
                    "from shop_app.cart import Cart\n\n"
                    "def checkout(cart: Cart, coupon_percent: float = 0.0) -> float:\n"
                    "    return cart.total\n"
                ),
            )
        ],
    )
    test_suite = ProposedTestSuite(
        rationale="Verify coupon calculation and invalid discount handling.",
        module_code=(
            "import pytest\n"
            "from shop_app.cart import Cart\n"
            "from shop_app.checkout import checkout\n\n"
            "def test_coupon_discount():\n"
            "    assert checkout(Cart(100.0), coupon_percent=10.0) == 90.0\n\n"
            "def test_negative_coupon_raises():\n"
            "    with pytest.raises(ValueError):\n"
            "        checkout(Cart(100.0), coupon_percent=-5.0)\n"
        ),
    )
    repaired_solution = ProposedSolution(
        summary="Implement apply_coupon on Cart and wire into checkout.",
        changes=[
            FileChange(
                path="shop_app/cart.py",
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
                path="shop_app/checkout.py",
                updated_content=(
                    "from shop_app.cart import Cart\n\n"
                    "def checkout(cart: Cart, coupon_percent: float = 0.0) -> float:\n"
                    "    if coupon_percent:\n"
                    "        cart.apply_coupon(coupon_percent)\n"
                    "    return cart.total * (1.0 - cart.discount_rate)\n"
                ),
            ),
        ],
    )
    return [task_batch, broken_solution, test_suite, repaired_solution]


def test_analysis_adapter_maps_teammate_output_and_excludes_tests(tmp_path):
    repo_dir = tmp_path / "repo"
    _create_git_repo(repo_dir)

    raw = analyze_repository(repo_dir)
    adapted = analysis_to_input(raw)

    assert adapted.commit_sha is not None
    paths = {f.path for f in adapted.files}
    assert "shop_app/cart.py" in paths
    assert "shop_app/checkout.py" in paths
    assert "tests/test_shop.py" not in paths
    assert adapted.dependencies["shop_app/checkout.py"] == ["shop_app/cart.py"]
    assert any(
        c.target_file == "shop_app/cart.py" and "shop_app/checkout.py" in c.potentially_affected_files
        for c in adapted.impact_candidates
    )


def test_end_to_end_pipeline_with_repair_and_export(tmp_path):
    repo_dir = tmp_path / "repo"
    export_dir = tmp_path / "exports"
    _create_git_repo(repo_dir)

    events: list[ProgressEvent] = []
    stub_llm = _EndToEndStubLLM(_stub_responses())
    result = run_pipeline(
        repo_dir,
        output_dir=export_dir,
        max_tasks=1,
        max_repair_attempts=2,
        selected_targets=["shop_app/cart.py"],
        llm_client=stub_llm,
        sandbox_runner=_UnitTestHarnessRunner(),
        on_progress=events.append,
    )

    assert result.accepted_count == 1
    assert result.rejected_count == 0
    assert len(result.exported_packages) == 1
    assert any(e.stage == "analysis" and e.status == "completed" for e in events)
    assert any(e.stage == "export" and e.status == "completed" for e in events)
    assert events[-1].progress_percent == 100
    assert events[-1].to_sse().startswith("data: ")

    task = result.tasks[0]
    assert task.status == "accepted"
    assert task.repair_attempts == 1
    assert task.validation.baseline == "passed"
    assert task.validation.reference_solution == "passed"
    assert task.validation.reverse_validation == "passed"

    pkg = Path(result.exported_packages[0])
    assert pkg.name == "challenge_001"
    assert {p.name for p in pkg.iterdir()} == {
        "problem.md",
        "metadata.json",
        "reference.patch",
        "test_generated.py",
        "validation.json",
        "dependency_graph.json",
        "README.md",
    }
    metadata = json.loads((pkg / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["commit_sha"] == result.commit_sha
    assert metadata["repair_attempts"] == 1


def test_cli_main_prints_json_summary(tmp_path, monkeypatch, capsys):
    repo_dir = tmp_path / "repo"
    export_dir = tmp_path / "cli_exports"
    _create_git_repo(repo_dir)

    stub_llm = _EndToEndStubLLM(_stub_responses())
    monkeypatch.setattr("main.LLMClient", lambda settings=None: stub_llm)
    monkeypatch.setattr("main.SandboxRunner", lambda config=None: _UnitTestHarnessRunner())

    exit_code = main([str(repo_dir), "--output", str(export_dir), "--max-tasks", "1"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["accepted_count"] == 1
    assert len(payload["exported_packages"]) == 1

