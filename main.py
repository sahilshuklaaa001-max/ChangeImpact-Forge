"""End-to-end orchestrator integrating repository intelligence with the AI engine."""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

if shutil.which("git") is None:
    _git_cmd_dir = Path(r"C:\Program Files\Git\cmd")
    if (_git_cmd_dir / "git.exe").is_file():
        os.environ["PATH"] = f"{_git_cmd_dir}{os.pathsep}{os.environ.get('PATH', '')}"

_SRC_DIR = Path(__file__).resolve().parent / "src"
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from changeimpact_forge import analyze_repository  # noqa: E402
from changeimpact_forge.ingestion.repository import read_source  # noqa: E402
from changeimpact_forge.models import Analysis  # noqa: E402

from config import Settings, load_settings  # noqa: E402
from export.benchmark_exporter import BenchmarkExporter  # noqa: E402
from generation.llm_client import LLMClient, LLMClientError  # noqa: E402
from generation.repair_agent import RepairAgent  # noqa: E402
from generation.solution_generator import SolutionGenerationError, SolutionGenerator  # noqa: E402
from generation.task_generator import TaskGenerator  # noqa: E402
from generation.test_generator import TestGenerationError, TestGenerator  # noqa: E402
from schemas import (  # noqa: E402
    AnalyzedFile,
    GeneratedTask,
    ImpactCandidate,
    RepositoryAnalysisInput,
)
from validation.sandbox_runner import SandboxConfig, SandboxRunner  # noqa: E402
from validation.validator import ThreeStageValidator  # noqa: E402

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    """Summary of an end-to-end ChangeImpact Forge generation and validation run."""

    repository_name: str
    commit_sha: str | None
    tasks: list[GeneratedTask] = field(default_factory=list)
    exported_packages: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def accepted_count(self) -> int:
        return sum(1 for t in self.tasks if t.status == "accepted")

    @property
    def rejected_count(self) -> int:
        return sum(1 for t in self.tasks if t.status == "rejected")

    def to_dict(self) -> dict:
        return {
            "repository_name": self.repository_name,
            "commit_sha": self.commit_sha,
            "total_tasks": len(self.tasks),
            "accepted_count": self.accepted_count,
            "rejected_count": self.rejected_count,
            "exported_packages": self.exported_packages,
            "errors": self.errors,
            "tasks": [t.model_dump() for t in self.tasks],
        }


def _is_test_file(rel_path: str) -> bool:
    parts = PurePosixPath(rel_path.replace("\\", "/")).parts
    if any(part in {"test", "tests"} for part in parts[:-1]):
        return True
    filename = parts[-1]
    return filename.startswith("test_") or filename.endswith("_test.py")


def analysis_to_input(
    analysis: Analysis,
    *,
    max_source_bytes: int = 200_000,
    exclude_tests: bool = True,
) -> RepositoryAnalysisInput:
    """Adapt teammate's Analysis model into the shared RepositoryAnalysisInput schema."""
    id_to_path = {mod_id: mod.path for mod_id, mod in analysis.modules.items()}

    analyzed_files: list[AnalyzedFile] = []
    included_ids: set[str] = set()

    for mod_id in sorted(analysis.modules):
        mod = analysis.modules[mod_id]
        if exclude_tests and _is_test_file(mod.path):
            continue
        included_ids.add(mod_id)

        try:
            source_code = read_source(
                analysis.repository.root,
                mod.path,
                max_bytes=max_source_bytes,
            )
        except (OSError, UnicodeError, ValueError) as exc:
            logger.warning("Skipping source read for %s: %s", mod.path, exc)
            source_code = ""

        functions = [
            sym.name
            for sym in mod.symbols
            if sym.kind in {"function", "async_function"}
        ]
        classes = [sym.name for sym in mod.symbols if sym.kind == "class"]
        imports = [imp.statement for imp in mod.imports]

        analyzed_files.append(
            AnalyzedFile(
                path=mod.path,
                functions=functions,
                classes=classes,
                imports=imports,
                source_code=source_code,
            )
        )

    dependencies: dict[str, list[str]] = {}
    for mod_id in sorted(included_ids):
        mod_path = id_to_path[mod_id]
        dep_paths = sorted(
            {
                id_to_path[target_id]
                for target_id in analysis.graph.successors(mod_id)
                if target_id in included_ids and target_id != mod_id
            }
        )
        dependencies[mod_path] = dep_paths

    impact_candidates: list[ImpactCandidate] = []
    for candidate in analysis.candidates:
        if candidate.module not in included_ids:
            continue
        affected = [
            id_to_path[dep_id]
            for dep_id in candidate.potentially_affected
            if dep_id in included_ids and dep_id != candidate.module
        ]
        if affected:
            impact_candidates.append(
                ImpactCandidate(
                    target_file=id_to_path[candidate.module],
                    potentially_affected_files=affected,
                )
            )

    return RepositoryAnalysisInput(
        repository_name=analysis.repository.name,
        repository_path=str(analysis.repository.root),
        commit_sha=analysis.repository.commit_sha,
        language="Python",
        files=analyzed_files,
        dependencies=dependencies,
        impact_candidates=impact_candidates,
    )


def run_pipeline(
    repo_path: str | Path,
    *,
    output_dir: str | Path = "outputs",
    max_tasks: int = 2,
    max_repair_attempts: int = 2,
    prefer_docker: bool = True,
    allow_local_fallback: bool = True,
    require_existing_tests: bool = True,
    llm_client: LLMClient | None = None,
    settings: Settings | None = None,
) -> PipelineResult:
    """Run repository analysis, generation, validation, repair, and export end-to-end."""
    raw_analysis = analyze_repository(repo_path)
    analysis_input = analysis_to_input(raw_analysis)

    client = llm_client or LLMClient(settings=settings or load_settings())
    task_gen = TaskGenerator(client)
    solution_gen = SolutionGenerator(client)
    test_gen = TestGenerator(client)

    runner = SandboxRunner(
        SandboxConfig(
            prefer_docker=prefer_docker,
            allow_local_fallback=allow_local_fallback,
        )
    )
    validator = ThreeStageValidator(
        runner=runner,
        require_existing_tests=require_existing_tests,
    )
    repair_agent = RepairAgent(
        client,
        validator,
        max_repair_attempts=max_repair_attempts,
    )
    exporter = BenchmarkExporter()

    proposed_tasks = task_gen.generate_tasks(analysis_input, max_tasks=max_tasks)
    final_tasks: list[GeneratedTask] = []
    exported_packages: list[str] = []
    errors: list[str] = []

    for task in proposed_tasks:
        try:
            task_with_patch = solution_gen.generate_solution(task, analysis_input)
            task_with_tests = test_gen.generate_tests(task_with_patch, analysis_input)
        except (LLMClientError, SolutionGenerationError, TestGenerationError) as exc:
            err_msg = f"{task.task_id}: generation failed: {exc}"
            logger.warning(err_msg)
            errors.append(err_msg)
            final_tasks.append(task.model_copy(update={"status": "failed"}))
            continue

        report = repair_agent.validate_and_repair(
            raw_analysis.repository.root,
            task_with_tests,
            analysis_input,
        )
        final_tasks.append(report.task)

        if report.task.status == "accepted":
            challenge_name = f"challenge_{len(exported_packages) + 1:03d}"
            pkg_dir = exporter.export_challenge(
                report.task,
                analysis_input,
                output_dir,
                challenge_name=challenge_name,
                report=report,
            )
            exported_packages.append(str(pkg_dir))
        elif report.failure_reason:
            errors.append(f"{report.task.task_id}: {report.failure_reason}")

    return PipelineResult(
        repository_name=analysis_input.repository_name,
        commit_sha=analysis_input.commit_sha,
        tasks=final_tasks,
        exported_packages=exported_packages,
        errors=errors,
    )


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="ChangeImpact Forge: generate and validate dependency-aware coding tasks."
    )
    parser.add_argument("repo_path", help="Path to the local Python repository to analyze.")
    parser.add_argument(
        "--output",
        default="outputs",
        help="Directory where verified benchmark packages will be exported (default: outputs).",
    )
    parser.add_argument(
        "--max-tasks",
        type=int,
        default=2,
        help="Maximum number of candidate tasks to generate (default: 2).",
    )
    parser.add_argument(
        "--max-repairs",
        type=int,
        default=2,
        help="Maximum automatic repair attempts per failed task (default: 2).",
    )
    parser.add_argument(
        "--require-docker",
        action="store_true",
        help="Fail instead of using local trusted fallback if Docker is unavailable.",
    )
    parser.add_argument(
        "--allow-no-baseline-tests",
        action="store_true",
        help="Allow repositories without existing Pytest tests to pass Stage 1 baseline.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = _build_arg_parser().parse_args(argv)
    result = run_pipeline(
        args.repo_path,
        output_dir=args.output,
        max_tasks=args.max_tasks,
        max_repair_attempts=args.max_repairs,
        allow_local_fallback=not args.require_docker,
        require_existing_tests=not args.allow_no_baseline_tests,
    )
    print(json.dumps(result.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

