"""Prepare a five-task batch using the existing injectable task generator."""

from typing import Protocol

from schemas import GeneratedTask, RepositoryAnalysisInput

from .eligibility import CLICK_BASE, EligibilityError, _normalized


class CandidateGenerator(Protocol):
    def generate_tasks(self, analysis: RepositoryAnalysisInput, *, max_tasks: int,
                       categories: list[str], require_concrete: bool) -> list[GeneratedTask]: ...


def generate_candidates(generator: CandidateGenerator, analysis: RepositoryAnalysisInput) -> list[GeneratedTask]:
    """Request five eligible-category candidates; do not validate or export them.

    Calling this function can invoke a model through the injected generator.
    Review of upstream novelty, diversity, patches, tests, and isolation remains
    mandatory before any generated code is executed.
    """
    if analysis.commit_sha != CLICK_BASE or analysis.repository_name.casefold() != "click":
        raise EligibilityError("Task generation requires the pinned Click base")
    tasks = generator.generate_tasks(analysis, max_tasks=5,
                                     categories=["feature_addition", "api_evolution"], require_concrete=True)
    if len(tasks) != 5:
        raise EligibilityError("The generator did not return five candidates")
    identifiers: set[str] = set()
    titles: set[str] = set()
    descriptions: set[str] = set()
    for task in tasks:
        title = _normalized(task.title)
        description = _normalized(task.description)
        if (task.category not in {"feature_addition", "api_evolution"}
                or not task.task_id.strip() or not title or not description
                or not any(item.strip() for item in task.acceptance_criteria)):
            raise EligibilityError("Candidate has ineligible category or missing information")
        if task.task_id in identifiers or title in titles or description in descriptions:
            raise EligibilityError("Duplicate candidate")
        identifiers.add(task.task_id)
        titles.add(title)
        descriptions.add(description)
    return tasks
