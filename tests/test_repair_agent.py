from pathlib import Path

from generation.repair_agent import RepairAgent
from generation.solution_generator import FileChange, ProposedSolution, build_unified_patch
from schemas import AnalyzedFile, GeneratedTask, RepositoryAnalysisInput
from validation.sandbox_runner import SandboxConfig, SandboxRunner
from validation.validator import ThreeStageValidator


class _QueuedLLMClient:
    def __init__(self, proposals: list[ProposedSolution]):
        self._proposals = list(proposals)
        self.calls = []

    def generate_structured(self, system_prompt, user_prompt, response_model, **kwargs):
        self.calls.append((system_prompt, user_prompt, response_model))
        return self._proposals.pop(0)


def _setup_repo(repo_dir: Path, *, failing_baseline: bool = False) -> tuple[RepositoryAnalysisInput, dict[str, str]]:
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

    analysis = RepositoryAnalysisInput(
        repository_name="shopping-app",
        repository_path=str(repo_dir),
        files=[
            AnalyzedFile(path="cart.py", source_code=files["cart.py"]),
            AnalyzedFile(path="checkout.py", source_code=files["checkout.py"]),
        ],
        dependencies={"checkout.py": ["cart.py"]},
    )
    return analysis, files


def _validator() -> ThreeStageValidator:
    runner = SandboxRunner(SandboxConfig(prefer_docker=False, allow_local_fallback=True, timeout_seconds=30.0))
    return ThreeStageValidator(runner=runner, require_existing_tests=True)


def _generated_test_code() -> str:
    return (
        "from cart import Cart\n"
        "from checkout import checkout\n\n"
        "def test_coupon_discount():\n"
        "    assert checkout(Cart(100.0), coupon_percent=10.0) == 90.0\n"
    )


def _fixed_solution_changes() -> list[FileChange]:
    return [
        FileChange(
            path="cart.py",
            updated_content=(
                "class Cart:\n"
                "    def __init__(self, total: float = 100.0):\n"
                "        self.total = total\n"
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
    ]


def test_repair_agent_recovers_failed_reference_solution(tmp_path):
    analysis, originals = _setup_repo(tmp_path)
    broken_patch = build_unified_patch(
        originals,
        [
            FileChange(
                path="checkout.py",
                updated_content=(
                    "from cart import Cart\n\n"
                    "def checkout(cart: Cart, coupon_percent: float = 0.0) -> float:\n"
                    "    return cart.total  # Forgot to apply discount\n"
                ),
            )
        ],
    )
    test_code = _generated_test_code()
    task = GeneratedTask(
        task_id="task_001",
        title="Add coupon discounts",
        description="Apply coupon discount across Cart and checkout.",
        category="feature_addition",
        affected_files=["cart.py", "checkout.py"],
        acceptance_criteria=["10% coupon gives 90.0"],
        reference_patch=broken_patch,
        generated_tests=[test_code],
    )

    stub_llm = _QueuedLLMClient([ProposedSolution(changes=_fixed_solution_changes())])
    agent = RepairAgent(stub_llm, _validator(), max_repair_attempts=2)

    report = agent.validate_and_repair(tmp_path, task, analysis)

    assert report.task.status == "accepted"
    assert report.task.repair_attempts == 1
    assert report.task.validation.reference_solution == "passed"
    assert report.task.validation.reverse_validation == "passed"
    assert report.task.generated_tests == [test_code]
    assert len(stub_llm.calls) == 1
    assert "reference_solution" in stub_llm.calls[0][1]


def test_repair_agent_stops_after_max_attempts_and_rejects(tmp_path):
    analysis, originals = _setup_repo(tmp_path)
    still_wrong = ProposedSolution(
        changes=[
            FileChange(
                path="checkout.py",
                updated_content=(
                    "from cart import Cart\n\n"
                    "def checkout(cart: Cart, coupon_percent: float = 0.0) -> float:\n"
                    "    return cart.total - coupon_percent  # Wrong formula\n"
                ),
            )
        ]
    )
    broken_patch = build_unified_patch(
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
    task = GeneratedTask(
        task_id="task_001",
        title="Add coupon discounts",
        description="Apply percentage coupon discount.",
        category="feature_addition",
        affected_files=["cart.py", "checkout.py"],
        acceptance_criteria=["10% coupon gives 90.0 on 100.0 and 180.0 on 200.0"],
        reference_patch=broken_patch,
        generated_tests=[
            "from cart import Cart\n"
            "from checkout import checkout\n\n"
            "def test_coupon_percent():\n"
            "    assert checkout(Cart(200.0), coupon_percent=10.0) == 180.0\n"
        ],
    )

    stub_llm = _QueuedLLMClient([still_wrong, still_wrong, still_wrong])
    agent = RepairAgent(stub_llm, _validator(), max_repair_attempts=2)

    report = agent.validate_and_repair(tmp_path, task, analysis)

    assert report.task.status == "rejected"
    assert report.task.repair_attempts == 2
    assert len(stub_llm.calls) == 2


def test_repair_agent_blocks_test_modification_and_rejects(tmp_path):
    analysis, originals = _setup_repo(tmp_path)
    broken_patch = build_unified_patch(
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
    cheat_attempt = ProposedSolution(
        changes=[
            FileChange(
                path="tests/test_existing.py",
                updated_content="def test_basic_checkout(): assert True\n",
            )
        ]
    )
    task = GeneratedTask(
        task_id="task_001",
        title="Add coupon discounts",
        description="Apply percentage coupon discount.",
        category="feature_addition",
        affected_files=["cart.py", "checkout.py"],
        acceptance_criteria=["10% coupon gives 90.0"],
        reference_patch=broken_patch,
        generated_tests=[_generated_test_code()],
    )

    stub_llm = _QueuedLLMClient([cheat_attempt, ProposedSolution(changes=_fixed_solution_changes())])
    agent = RepairAgent(stub_llm, _validator(), max_repair_attempts=2)

    report = agent.validate_and_repair(tmp_path, task, analysis)

    assert report.task.status == "accepted"
    assert report.task.repair_attempts == 2


def test_repair_agent_does_not_call_llm_on_baseline_or_reverse_failure(tmp_path):
    analysis, originals = _setup_repo(tmp_path, failing_baseline=True)
    task = GeneratedTask(
        task_id="task_001",
        title="Add coupon discounts",
        description="Apply percentage coupon discount.",
        category="feature_addition",
        affected_files=["cart.py", "checkout.py"],
        acceptance_criteria=["10% coupon gives 90.0"],
        reference_patch=build_unified_patch(originals, _fixed_solution_changes()),
        generated_tests=[_generated_test_code()],
    )

    stub_llm = _QueuedLLMClient([ProposedSolution(changes=_fixed_solution_changes())])
    agent = RepairAgent(stub_llm, _validator(), max_repair_attempts=2)

    report = agent.validate_and_repair(tmp_path, task, analysis)

    assert report.task.status == "rejected"
    assert report.task.repair_attempts == 0
    assert stub_llm.calls == []
