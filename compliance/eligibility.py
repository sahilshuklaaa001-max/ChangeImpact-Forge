"""Eligibility screening; semantic novelty still needs documented human review."""

from dataclasses import dataclass
import re
from collections.abc import Mapping, Sequence

from schemas import GeneratedTask


CLICK_BASE = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"


class EligibilityError(ValueError):
    """A task batch cannot yet be submitted as eligible."""


@dataclass(frozen=True)
class UpstreamReview:
    """Review evidence, not an automated proof of semantic novelty."""

    base_commit: str
    reviewed_upstream_revision: str
    rationale: str
    distinct_from_other_tasks: bool
    feature_not_already_available: bool


def _normalized(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def check_batch(
    tasks: Sequence[GeneratedTask], *, base_commit: str,
    reviews: Mapping[str, UpstreamReview], expected_count: int = 5,
) -> None:
    """Reject unsupported categories, duplicate text and undocumented reviews.

    Passing is a screening result only. Reviews must be based on actual upstream
    inspection; no lexical comparison can prove semantic novelty or diversity.
    """
    if base_commit != CLICK_BASE:
        raise EligibilityError("All tasks must use the pinned Click base commit")
    if len(tasks) != expected_count or expected_count < 1:
        raise EligibilityError("The task batch does not have the required count")
    ids: set[str] = set()
    titles: set[str] = set()
    descriptions: set[str] = set()
    for task in tasks:
        if task.category not in {"feature_addition", "api_evolution"}:
            raise EligibilityError("Only feature additions and behavioral API changes are eligible")
        title, description = _normalized(task.title), _normalized(task.description)
        if (not task.task_id.strip() or not title or not description
                or not any(item.strip() for item in task.acceptance_criteria)):
            raise EligibilityError("Task identifiers, content and acceptance criteria are required")
        if task.task_id in ids or title in titles or description in descriptions:
            raise EligibilityError("Duplicate task identifier, title or description")
        ids.add(task.task_id)
        titles.add(title)
        descriptions.add(description)
        review = reviews.get(task.task_id)
        if (review is None or review.base_commit != base_commit
                or not re.fullmatch(r"[0-9a-f]{40}", review.reviewed_upstream_revision)
                or not review.rationale.strip() or not review.distinct_from_other_tasks
                or not review.feature_not_already_available):
            raise EligibilityError("Documented upstream and distinctness review is required")
