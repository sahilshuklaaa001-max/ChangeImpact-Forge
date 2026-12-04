"""Exports verified coding challenges as structured benchmark packages."""

from __future__ import annotations

import json
import re
from pathlib import Path

from schemas import GeneratedTask, RepositoryAnalysisInput
from validation.validator import ValidationReport


class BenchmarkExportError(RuntimeError):
    """Raised when a task cannot be exported safely as a verified benchmark."""


def _safe_challenge_dir_name(task_id: str, challenge_name: str | None) -> str:
    if challenge_name is not None:
        candidate = challenge_name.strip()
    else:
        match = re.search(r"(\d+)$", task_id.strip())
        candidate = f"challenge_{int(match.group(1)):03d}" if match else f"challenge_{task_id.strip()}"

    if not re.fullmatch(r"[A-Za-z0-9_-]+", candidate):
        raise BenchmarkExportError(f"Unsafe challenge directory name: {candidate!r}")
    return candidate


def _verify_exportable(task: GeneratedTask) -> None:
    if task.status != "accepted":
        raise BenchmarkExportError(
            f"Cannot export task {task.task_id!r} with status={task.status!r}; only accepted tasks may be exported."
        )
    v = task.validation
    if not (
        v.baseline == "passed"
        and v.reference_solution == "passed"
        and v.reverse_validation == "passed"
    ):
        raise BenchmarkExportError(
            f"Task {task.task_id!r} did not pass all three validation stages."
        )
    if v.regressions:
        raise BenchmarkExportError(
            f"Task {task.task_id!r} has unresolved regressions: {v.regressions}"
        )
    if not task.reference_patch.strip():
        raise BenchmarkExportError(f"Task {task.task_id!r} has an empty reference_patch.")
    if not task.generated_tests or not "\n".join(task.generated_tests).strip():
        raise BenchmarkExportError(f"Task {task.task_id!r} has no generated tests.")


def _render_problem_markdown(task: GeneratedTask, analysis: RepositoryAnalysisInput) -> str:
    criteria_lines = "\n".join(f"- {item}" for item in task.acceptance_criteria)
    affected_lines = "\n".join(f"- `{path}`" for path in task.affected_files)
    commit_display = analysis.commit_sha or "unavailable"
    return (
        f"# {task.title}\n\n"
        f"- **Task ID**: `{task.task_id}`\n"
        f"- **Category**: `{task.category}`\n"
        f"- **Repository**: `{analysis.repository_name}`\n"
        f"- **Base Commit**: `{commit_display}`\n\n"
        f"## Problem Description\n\n{task.description}\n\n"
        f"## Affected Modules\n\n{affected_lines}\n\n"
        f"## Acceptance Criteria\n\n{criteria_lines}\n"
    )


def _render_readme_markdown(
    task: GeneratedTask,
    analysis: RepositoryAnalysisInput,
    package_name: str,
) -> str:
    commit_display = analysis.commit_sha or "unavailable"
    return (
        f"# Benchmark Package: {package_name} ({task.task_id})\n\n"
        f"## Overview\n\n"
        f"- **Title**: {task.title}\n"
        f"- **Category**: `{task.category}`\n"
        f"- **Repository**: `{analysis.repository_name}`\n"
        f"- **Commit SHA**: `{commit_display}`\n"
        f"- **Affected Modules**: {', '.join(f'`{p}`' for p in task.affected_files)}\n\n"
        f"## Agent vs. Evaluation File Separation\n\n"
        f"Provide **only** the agent-facing files to an evaluated coding agent:\n"
        f"- `problem.md`\n"
        f"- `metadata.json`\n"
        f"- `dependency_graph.json`\n\n"
        f"Keep the private answer key and hidden tests separated during evaluation:\n"
        f"- `reference.patch` (reference solution)\n"
        f"- `test_generated.py` (hidden evaluation Pytest suite)\n"
        f"- `validation.json` (three-stage verification record)\n\n"
        f"## Execution Instructions\n\n"
        f"1. Check out `{analysis.repository_name}` at commit `{commit_display}` in an isolated workspace.\n"
        f"2. Verify baseline existing tests:\n"
        f"   ```bash\n   pytest\n   ```\n"
        f"3. Apply the candidate solution (or verify with `git apply reference.patch`).\n"
        f"4. Copy `test_generated.py` into the isolated workspace and run Pytest:\n"
        f"   ```bash\n   pytest\n   pytest test_generated.py\n   ```\n"
    )


class BenchmarkExporter:
    """Writes verified challenges into structured, reproducible benchmark directories."""

    AGENT_FACING_FILES = ("problem.md", "metadata.json", "dependency_graph.json")
    PRIVATE_EVALUATION_FILES = ("reference.patch", "test_generated.py", "validation.json")

    def export_challenge(
        self,
        task: GeneratedTask,
        analysis: RepositoryAnalysisInput,
        output_dir: str | Path,
        *,
        challenge_name: str | None = None,
        report: ValidationReport | None = None,
        require_accepted: bool = True,
    ) -> Path:
        """Export a single verified challenge into `<output_dir>/<challenge_name>`."""
        if require_accepted:
            _verify_exportable(task)

        package_name = _safe_challenge_dir_name(task.task_id, challenge_name)
        base_dir = Path(output_dir)
        package_dir = base_dir / package_name
        package_dir.mkdir(parents=True, exist_ok=True)

        metadata_payload = {
            "task_id": task.task_id,
            "title": task.title,
            "category": task.category,
            "repository_name": analysis.repository_name,
            "commit_sha": analysis.commit_sha,
            "language": analysis.language,
            "affected_files": task.affected_files,
            "acceptance_criteria": task.acceptance_criteria,
            "status": task.status,
            "repair_attempts": task.repair_attempts,
            "agent_facing_files": list(self.AGENT_FACING_FILES),
            "private_evaluation_files": list(self.PRIVATE_EVALUATION_FILES),
        }

        dependency_payload = {
            "repository_name": analysis.repository_name,
            "commit_sha": analysis.commit_sha,
            "dependencies": analysis.dependencies,
            "impact_candidates": [c.model_dump() for c in analysis.impact_candidates],
        }

        validation_payload = task.validation.model_dump()
        validation_payload["status"] = task.status
        validation_payload["repair_attempts"] = task.repair_attempts
        if report is not None:
            validation_payload["execution_mode"] = report.execution_mode
            validation_payload["disclosure"] = report.disclosure

        (package_dir / "problem.md").write_text(
            _render_problem_markdown(task, analysis),
            encoding="utf-8",
        )
        (package_dir / "metadata.json").write_text(
            json.dumps(metadata_payload, indent=2) + "\n",
            encoding="utf-8",
        )
        (package_dir / "dependency_graph.json").write_text(
            json.dumps(dependency_payload, indent=2) + "\n",
            encoding="utf-8",
        )
        (package_dir / "reference.patch").write_text(
            task.reference_patch,
            encoding="utf-8",
        )
        (package_dir / "test_generated.py").write_text(
            "\n\n".join(task.generated_tests).rstrip() + "\n",
            encoding="utf-8",
        )
        (package_dir / "validation.json").write_text(
            json.dumps(validation_payload, indent=2) + "\n",
            encoding="utf-8",
        )
        (package_dir / "README.md").write_text(
            _render_readme_markdown(task, analysis, package_name),
            encoding="utf-8",
        )

        return package_dir

    def export_accepted_batch(
        self,
        tasks: list[GeneratedTask],
        analysis: RepositoryAnalysisInput,
        output_dir: str | Path,
    ) -> list[Path]:
        """Export all accepted tasks in `tasks` as numbered challenge packages."""
        exported: list[Path] = []
        for idx, task in enumerate((t for t in tasks if t.status == "accepted"), start=1):
            package_dir = self.export_challenge(
                task,
                analysis,
                output_dir,
                challenge_name=f"challenge_{idx:03d}",
                require_accepted=True,
            )
            exported.append(package_dir)
        return exported
