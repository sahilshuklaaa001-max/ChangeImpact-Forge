"""Dependency-aware coding challenge generator."""

from __future__ import annotations

import logging
from collections import deque
from typing import Sequence

from pydantic import BaseModel, Field

from generation.llm_client import LLMClient
from generation.prompts import TASK_GENERATION_SYSTEM_PROMPT, build_task_generation_prompt
from schemas import GeneratedTask, RepositoryAnalysisInput, TaskCategory, ValidationSummary

logger = logging.getLogger(__name__)


class TaskGenerationError(RuntimeError):
    """Raised when no valid dependency-aware tasks can be produced."""


class ProposedTask(BaseModel):
    """Intermediate structured task returned by the LLM before graph validation."""

    title: str
    description: str
    category: TaskCategory
    affected_files: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    trigger: str = ""
    example_input: str = ""
    expected_output: str = ""
    backward_compatibility: str = ""


class TaskGenerationBatch(BaseModel):
    """Structured batch of proposed coding tasks."""

    tasks: list[ProposedTask] = Field(default_factory=list)


def _build_connectivity_graph(analysis: RepositoryAnalysisInput) -> dict[str, set[str]]:
    """Build an undirected module adjacency map from dependencies and impact candidates."""
    adjacency: dict[str, set[str]] = {}

    def _add_edge(a: str, b: str) -> None:
        if a == b:
            return
        adjacency.setdefault(a, set()).add(b)
        adjacency.setdefault(b, set()).add(a)

    for source, targets in analysis.dependencies.items():
        adjacency.setdefault(source, set())
        for target in targets:
            _add_edge(source, target)

    for candidate in analysis.impact_candidates:
        adjacency.setdefault(candidate.target_file, set())
        for affected in candidate.potentially_affected_files:
            _add_edge(candidate.target_file, affected)

    return adjacency


def _has_connected_pair(adjacency: dict[str, set[str]], known_files: set[str]) -> bool:
    """Return True if at least two known repository files share a dependency edge."""
    for node, neighbors in adjacency.items():
        if known_files and node not in known_files:
            continue
        for neighbor in neighbors:
            if not known_files or neighbor in known_files:
                return True
    return False


def _is_connected_subset(files: list[str], adjacency: dict[str, set[str]]) -> bool:
    """Check that all files form a single connected component in the dependency graph."""
    if len(files) < 2:
        return False
    target_set = set(files)
    visited: set[str] = {files[0]}
    queue: deque[str] = deque([files[0]])

    while queue:
        current = queue.popleft()
        for neighbor in adjacency.get(current, ()):
            if neighbor in target_set and neighbor not in visited:
                visited.add(neighbor)
                queue.append(neighbor)

    return len(visited) == len(target_set)


class TaskGenerator:
    """Generates and dependency-validates multi-module coding challenges."""

    def __init__(self, llm_client: LLMClient) -> None:
        self._llm = llm_client

    def generate_tasks(
        self,
        analysis: RepositoryAnalysisInput,
        *,
        max_tasks: int = 3,
        categories: Sequence[TaskCategory] | None = None,
        selected_targets: Sequence[str] | None = None,
        require_concrete: bool = False,
    ) -> list[GeneratedTask]:
        """Generate up to max_tasks validated dependency-aware challenges."""
        if max_tasks < 1:
            raise ValueError("max_tasks must be at least 1.")

        known_files = {f.path for f in analysis.files}
        adjacency = _build_connectivity_graph(analysis)
        if not _has_connected_pair(adjacency, known_files):
            raise TaskGenerationError(
                "Repository analysis has fewer than two connected modules; "
                "cannot generate dependency-aware tasks."
            )

        selected_set = (
            {s.strip() for s in selected_targets if s.strip()}
            if selected_targets
            else set()
        )
        if selected_set:
            unknown_targets = sorted(selected_set - known_files) if known_files else []
            if unknown_targets:
                raise TaskGenerationError(
                    f"Selected target(s) not found in repository analysis: {', '.join(unknown_targets)}"
                )
            has_connected_target = any(
                any(not known_files or nbr in known_files for nbr in adjacency.get(t, ()))
                for t in selected_set
            )
            if not has_connected_target:
                raise TaskGenerationError(
                    "Selected impact target(s) have no connected dependent modules."
                )

        user_prompt = build_task_generation_prompt(
            analysis,
            max_tasks=max_tasks,
            categories=categories,
            selected_targets=sorted(selected_set) if selected_set else None,
        )
        batch = self._llm.generate_structured(
            system_prompt=TASK_GENERATION_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            response_model=TaskGenerationBatch,
        )

        accepted: list[GeneratedTask] = []
        rejection_reasons: list[str] = []

        for proposal in batch.tasks:
            reason = self._validate_proposal(
                proposal,
                known_files,
                adjacency,
                selected_set=selected_set,
                require_concrete=require_concrete,
            )
            if reason is not None:
                rejection_reasons.append(f"{proposal.title!r}: {reason}")
                logger.info("Rejected proposed task %r: %s", proposal.title, reason)
                continue

            unique_files = list(dict.fromkeys(f.strip() for f in proposal.affected_files if f.strip()))
            criteria = [c.strip() for c in proposal.acceptance_criteria if c.strip()]
            task_index = len(accepted) + 1
            description = proposal.description.strip()
            if require_concrete:
                description += (f"\nTrigger: {proposal.trigger.strip()}\nExample input: {proposal.example_input.strip()}"
                                f"\nExpected output: {proposal.expected_output.strip()}"
                                f"\nBackward compatibility: {proposal.backward_compatibility.strip()}")
            accepted.append(
                GeneratedTask(
                    task_id=f"task_{task_index:03d}",
                    title=proposal.title.strip(),
                    description=description,
                    category=proposal.category,
                    affected_files=unique_files,
                    acceptance_criteria=criteria,
                    validation=ValidationSummary(),
                    status="pending",
                )
            )
            if len(accepted) >= max_tasks:
                break

        if not accepted:
            detail = "; ".join(rejection_reasons) if rejection_reasons else "LLM returned zero tasks."
            raise TaskGenerationError(f"No valid dependency-aware tasks generated: {detail}")

        return accepted

    @staticmethod
    def _validate_proposal(
        proposal: ProposedTask,
        known_files: set[str],
        adjacency: dict[str, set[str]],
        *,
        selected_set: set[str] | None = None,
        require_concrete: bool = False,
    ) -> str | None:
        if not proposal.title.strip():
            return "empty title"
        if not proposal.description.strip():
            return "empty description"
        if require_concrete:
            if proposal.category not in {"feature_addition", "api_evolution"}:
                return "not an eligible feature or behavioral change"
            if any(not value.strip() for value in (proposal.trigger, proposal.example_input,
                                                    proposal.expected_output, proposal.backward_compatibility)):
                return "missing concrete trigger, example input, expected output, or compatibility behavior"

        criteria = [c.strip() for c in proposal.acceptance_criteria if c.strip()]
        if not criteria:
            return "missing acceptance criteria"

        unique_files = list(dict.fromkeys(f.strip() for f in proposal.affected_files if f.strip()))
        if len(unique_files) < 2:
            return f"requires at least 2 affected files, got {len(unique_files)}"

        if known_files:
            unknown = [path for path in unique_files if path not in known_files]
            if unknown:
                return f"references unknown file(s): {', '.join(unknown)}"

        if not _is_connected_subset(unique_files, adjacency):
            return f"affected files are not connected in dependency graph: {unique_files}"

        if selected_set and not (set(unique_files) & selected_set):
            return (
                f"affected files {unique_files} do not include any dashboard-selected "
                f"impact target ({sorted(selected_set)})"
            )

        return None
