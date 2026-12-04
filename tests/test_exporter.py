import json

import pytest

from export.benchmark_exporter import BenchmarkExportError, BenchmarkExporter
from schemas import (
    AnalyzedFile,
    GeneratedTask,
    ImpactCandidate,
    RepositoryAnalysisInput,
    ValidationSummary,
)


def _sample_analysis() -> RepositoryAnalysisInput:
    return RepositoryAnalysisInput(
        repository_name="shopping-app",
        repository_path="/mock/shopping-app",
        commit_sha="deadbeef1234",
        language="Python",
        files=[
            AnalyzedFile(path="cart.py", source_code="pass\n"),
            AnalyzedFile(path="checkout.py", source_code="pass\n"),
        ],
        dependencies={"checkout.py": ["cart.py"]},
        impact_candidates=[
            ImpactCandidate(target_file="cart.py", potentially_affected_files=["checkout.py"])
        ],
    )


def _accepted_task() -> GeneratedTask:
    return GeneratedTask(
        task_id="task_001",
        title="Implement coupon discounts",
        description="Support applying percentage coupon discounts across cart and checkout.",
        category="feature_addition",
        affected_files=["cart.py", "checkout.py"],
        acceptance_criteria=["10% coupon reduces total by 10%"],
        reference_patch="diff --git a/cart.py b/cart.py\n--- a/cart.py\n+++ b/cart.py\n@@ -1 +1 @@\n-pass\n+DISCOUNT = 0.1\n",
        generated_tests=["def test_coupon_secret():\n    assert 90 == 90\n"],
        validation=ValidationSummary(
            baseline="passed",
            reference_solution="passed",
            reverse_validation="passed",
            regressions=[],
            execution_time_seconds=1.25,
        ),
        repair_attempts=1,
        status="accepted",
    )


def test_exports_complete_benchmark_package_with_agent_separation(tmp_path):
    exporter = BenchmarkExporter()
    task = _accepted_task()
    analysis = _sample_analysis()

    package_dir = exporter.export_challenge(task, analysis, tmp_path)

    assert package_dir == tmp_path / "challenge_001"
    expected_files = {
        "problem.md",
        "metadata.json",
        "reference.patch",
        "test_generated.py",
        "validation.json",
        "dependency_graph.json",
        "README.md",
    }
    assert {p.name for p in package_dir.iterdir()} == expected_files

    metadata = json.loads((package_dir / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["task_id"] == "task_001"
    assert metadata["commit_sha"] == "deadbeef1234"
    assert metadata["category"] == "feature_addition"
    assert metadata["affected_files"] == ["cart.py", "checkout.py"]
    assert "reference_patch" not in metadata
    assert "generated_tests" not in metadata

    problem_md = (package_dir / "problem.md").read_text(encoding="utf-8")
    assert "Implement coupon discounts" in problem_md
    assert "DISCOUNT = 0.1" not in problem_md
    assert "test_coupon_secret" not in problem_md

    validation = json.loads((package_dir / "validation.json").read_text(encoding="utf-8"))
    assert validation["baseline"] == "passed"
    assert validation["reference_solution"] == "passed"
    assert validation["reverse_validation"] == "passed"
    assert validation["repair_attempts"] == 1

    dep_graph = json.loads((package_dir / "dependency_graph.json").read_text(encoding="utf-8"))
    assert dep_graph["dependencies"] == {"checkout.py": ["cart.py"]}


def test_refuses_to_export_unaccepted_or_incomplete_task(tmp_path):
    exporter = BenchmarkExporter()
    analysis = _sample_analysis()

    rejected_task = _accepted_task().model_copy(update={"status": "rejected"})
    with pytest.raises(BenchmarkExportError, match="only accepted tasks"):
        exporter.export_challenge(rejected_task, analysis, tmp_path)

    failed_reverse = _accepted_task().model_copy(
        update={
            "validation": ValidationSummary(
                baseline="passed",
                reference_solution="passed",
                reverse_validation="failed",
            )
        }
    )
    with pytest.raises(BenchmarkExportError, match="three validation stages"):
        exporter.export_challenge(failed_reverse, analysis, tmp_path)


def test_rejects_unsafe_challenge_name(tmp_path):
    exporter = BenchmarkExporter()
    with pytest.raises(BenchmarkExportError, match="Unsafe challenge directory"):
        exporter.export_challenge(
            _accepted_task(),
            _sample_analysis(),
            tmp_path,
            challenge_name="../escape",
        )


def test_export_accepted_batch_skips_rejected_tasks(tmp_path):
    exporter = BenchmarkExporter()
    analysis = _sample_analysis()
    accepted = _accepted_task()
    rejected = _accepted_task().model_copy(update={"task_id": "task_002", "status": "rejected"})

    exported = exporter.export_accepted_batch([rejected, accepted], analysis, tmp_path)

    assert len(exported) == 1
    assert exported[0].name == "challenge_001"
