"""Reference implementation generator producing Git-compatible patches."""

from __future__ import annotations

import ast
import difflib
from pathlib import PurePosixPath
from typing import Sequence

from pydantic import BaseModel, Field

from generation.llm_client import LLMClient
from generation.prompts import (
    SOLUTION_GENERATION_SYSTEM_PROMPT,
    build_solution_generation_prompt,
)
from schemas import GeneratedTask, RepositoryAnalysisInput


class SolutionGenerationError(RuntimeError):
    """Raised when a valid reference implementation patch cannot be produced."""


class FileChange(BaseModel):
    """Complete updated content for a single modified file."""

    path: str
    updated_content: str


class ProposedSolution(BaseModel):
    """Structured reference implementation output from the LLM."""

    summary: str = ""
    changes: list[FileChange] = Field(default_factory=list)


def normalize_safe_relative_path(raw_path: str) -> str:
    """Validate that a patch path is strictly relative and free of traversal."""
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned:
        raise SolutionGenerationError("Empty file path in proposed solution.")
    if cleaned.startswith("/") or (len(cleaned) >= 2 and cleaned[1] == ":"):
        raise SolutionGenerationError(f"Absolute or drive-qualified path is forbidden: {raw_path!r}")

    posix_path = PurePosixPath(cleaned)
    if posix_path.is_absolute() or ".." in posix_path.parts or "." in posix_path.parts:
        raise SolutionGenerationError(f"Unsafe relative path in proposed solution: {raw_path!r}")
    return posix_path.as_posix()


def _is_test_path(rel_path: str) -> bool:
    parts = PurePosixPath(rel_path).parts
    if any(part in {"test", "tests"} for part in parts[:-1]):
        return True
    filename = parts[-1]
    return filename.startswith("test_") or filename.endswith("_test.py")


def _ensure_trailing_newline(text: str) -> str:
    normalized = text.replace("\r\n", "\n")
    if normalized and not normalized.endswith("\n"):
        return normalized + "\n"
    return normalized


def build_unified_patch(
    original_files: dict[str, str],
    changes: Sequence[FileChange],
) -> str:
    """Build a Git-compatible unified diff from validated FileChange items."""
    patch_sections: list[str] = []

    for change in changes:
        rel_path = normalize_safe_relative_path(change.path)
        if rel_path not in original_files:
            raise SolutionGenerationError(f"Original source unavailable for {rel_path!r}.")

        original_text = _ensure_trailing_newline(original_files[rel_path])
        updated_text = _ensure_trailing_newline(change.updated_content)
        if original_text == updated_text:
            continue

        diff_lines = list(
            difflib.unified_diff(
                original_text.splitlines(),
                updated_text.splitlines(),
                fromfile=f"a/{rel_path}",
                tofile=f"b/{rel_path}",
                lineterm="",
            )
        )
        if not diff_lines:
            continue

        header = f"diff --git a/{rel_path} b/{rel_path}"
        patch_sections.append("\n".join([header, *diff_lines]))

    if not patch_sections:
        raise SolutionGenerationError("Proposed solution introduced no actual file changes.")

    return "\n".join(patch_sections) + "\n"


class SolutionGenerator:
    """Generates and validates Git-compatible reference patches for a task."""

    def __init__(self, llm_client: LLMClient) -> None:
        self._llm = llm_client

    def generate_solution(
        self,
        task: GeneratedTask,
        analysis: RepositoryAnalysisInput,
        *,
        max_source_chars_per_file: int = 8000,
    ) -> GeneratedTask:
        """Generate a reference patch for `task` and return an updated copy."""
        if not 1 <= max_source_chars_per_file <= 16000:
            raise SolutionGenerationError("Source context limit must be between 1 and 16000 characters.")
        if not task.affected_files:
            raise SolutionGenerationError("Task has no affected_files specified.")

        file_map = {normalize_safe_relative_path(f.path): f.source_code for f in analysis.files}
        allowed_files = {normalize_safe_relative_path(p) for p in task.affected_files}

        missing = [p for p in allowed_files if p not in file_map]
        if missing:
            raise SolutionGenerationError(
                f"Task references files missing from analysis source data: {', '.join(sorted(missing))}"
            )

        user_prompt = build_solution_generation_prompt(task, analysis, max_source_chars_per_file=max_source_chars_per_file)
        proposal = self._llm.generate_structured(
            system_prompt=SOLUTION_GENERATION_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            response_model=ProposedSolution,
        )

        validated_changes = self._validate_changes(proposal.changes, allowed_files, file_map)
        patch = build_unified_patch(file_map, validated_changes)
        return task.model_copy(update={"reference_patch": patch})

    @staticmethod
    def _validate_changes(
        changes: Sequence[FileChange],
        allowed_files: set[str],
        file_map: dict[str, str],
    ) -> list[FileChange]:
        if not changes:
            raise SolutionGenerationError("LLM returned no file changes.")

        seen_paths: set[str] = set()
        validated: list[FileChange] = []

        for change in changes:
            rel_path = normalize_safe_relative_path(change.path)
            if rel_path in seen_paths:
                raise SolutionGenerationError(f"Duplicate file change for {rel_path!r}.")
            seen_paths.add(rel_path)

            if _is_test_path(rel_path):
                raise SolutionGenerationError(
                    f"Reference solution must not modify test files: {rel_path!r}."
                )
            if rel_path not in allowed_files:
                raise SolutionGenerationError(
                    f"Reference solution attempted to modify non-target file {rel_path!r}."
                )
            if rel_path not in file_map:
                raise SolutionGenerationError(f"Unknown file path {rel_path!r}.")

            if rel_path.endswith(".py"):
                try:
                    ast.parse(change.updated_content)
                except SyntaxError as exc:
                    raise SolutionGenerationError(
                        f"Generated Python code for {rel_path!r} has invalid syntax: {exc}"
                    ) from exc

            validated.append(FileChange(path=rel_path, updated_content=change.updated_content))

        return validated
