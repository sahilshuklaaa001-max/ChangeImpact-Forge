"""Automated Pytest test generator with static quality checks."""

from __future__ import annotations

import ast
from pathlib import PurePosixPath

from pydantic import BaseModel, Field

from generation.focused_solution import screen_collection_imports
from generation.llm_client import LLMClient
from generation.prompts import (
    TEST_GENERATION_SYSTEM_PROMPT,
    build_test_generation_prompt,
)
from schemas import GeneratedTask, RepositoryAnalysisInput


class TestGenerationError(RuntimeError):
    """Raised when generated Pytest code fails syntax or quality validation."""

    __test__ = False


class ProposedTestSuite(BaseModel):
    """Structured Pytest test module returned by the LLM."""

    rationale: str = ""
    module_code: str = Field(default="")


def extract_test_names(module_code: str) -> list[str]:
    """Parse Python test code and return top-level test function names."""
    tree = ast.parse(module_code)
    return [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    ]


def _is_constant_truth_assert(node: ast.Assert) -> bool:
    test_expr = node.test
    if isinstance(test_expr, ast.Constant):
        return bool(test_expr.value)
    if isinstance(test_expr, ast.Compare) and isinstance(test_expr.left, ast.Constant):
        if all(isinstance(comp, ast.Constant) for comp in test_expr.comparators):
            return True
    return False


def _function_has_meaningful_assertion(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    has_non_trivial_assert = False
    has_pytest_raises = False

    for node in ast.walk(fn):
        if isinstance(node, ast.Assert) and not _is_constant_truth_assert(node):
            has_non_trivial_assert = True
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "raises":
                has_pytest_raises = True
            elif isinstance(func, ast.Name) and func.id == "raises":
                has_pytest_raises = True

    return has_non_trivial_assert or has_pytest_raises


def _candidate_module_names(file_paths: list[str]) -> set[str]:
    names: set[str] = set()
    for raw in file_paths:
        posix = PurePosixPath(raw.replace("\\", "/"))
        stem = posix.stem
        if stem != "__init__":
            names.add(stem)
        for part in posix.parts[:-1]:
            if part not in {"src", "."}:
                names.add(part)
    return names


def _imported_names(tree: ast.Module) -> set[str]:
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.update(alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.update(node.module.split("."))
            for alias in node.names:
                imported.add(alias.name)
    return imported


def validate_test_module(module_code: str, target_files: list[str]) -> list[str]:
    """Validate syntax, meaningful assertions, and target-module imports."""
    stripped = module_code.strip()
    if not stripped:
        raise TestGenerationError("Generated test suite is empty.")

    try:
        tree = ast.parse(stripped)
    except SyntaxError as exc:
        raise TestGenerationError(f"Generated test suite has invalid Python syntax: {exc}") from exc

    test_fns = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    ]
    if not test_fns:
        raise TestGenerationError("Generated test suite defines no top-level test_* functions.")

    for fn in test_fns:
        if not _function_has_meaningful_assertion(fn):
            raise TestGenerationError(
                f"Test function {fn.name!r} lacks a meaningful assertion or pytest.raises check."
            )

    expected_modules = _candidate_module_names(target_files)
    if expected_modules:
        imported = _imported_names(tree)
        if not (expected_modules & imported):
            raise TestGenerationError(
                "Generated test suite does not import any module under test."
            )

    return [fn.name for fn in test_fns]


class TestGenerator:
    """Generates independent Pytest suites for multi-module coding tasks."""

    __test__ = False

    def __init__(self, llm_client: LLMClient) -> None:
        self._llm = llm_client

    def generate_tests(
        self,
        task: GeneratedTask,
        analysis: RepositoryAnalysisInput,
        *,
        max_attempts: int = 2,
    ) -> GeneratedTask:
        """Generate and validate Pytest tests for `task` without using reference_patch."""
        if not task.affected_files:
            raise TestGenerationError("Task has no affected_files specified.")

        user_prompt = build_test_generation_prompt(task, analysis)
        target_files = list(task.affected_files) or [f.path for f in analysis.files]
        last_error: TestGenerationError | None = None

        for attempt in range(1, max_attempts + 1):
            prompt = user_prompt
            if last_error is not None:
                prompt = (
                    f"{user_prompt}\n\n"
                    f"PREVIOUS ATTEMPT FAILED VALIDATION ({last_error}). "
                    "Fix the Python syntax and ensure every `test_*` function has an explicit `assert` or `pytest.raises`."
                )
            proposal = self._llm.generate_structured(
                system_prompt=TEST_GENERATION_SYSTEM_PROMPT,
                user_prompt=prompt,
                response_model=ProposedTestSuite,
            )
            try:
                validate_test_module(proposal.module_code, target_files)
                base_modules = {('click' if f.path == 'src/click/__init__.py' else 'click.' + PurePosixPath(f.path).stem): f.source_code
                                for f in analysis.files if f.path.startswith('src/click/')}
                collection_issues = screen_collection_imports(proposal.module_code, base_modules)
                if collection_issues:
                    raise TestGenerationError('; '.join(collection_issues))
                normalized_code = proposal.module_code.replace("\r\n", "\n").strip() + "\n"
                return task.model_copy(update={"generated_tests": [normalized_code]})
            except TestGenerationError as exc:
                last_error = exc

        assert last_error is not None
        raise last_error
