"""No model calls, generated code execution, or external repository execution."""

import pytest

from compliance.eligibility import CLICK_BASE, EligibilityError, UpstreamReview, check_batch
from compliance.generation import generate_candidates
from schemas import GeneratedTask, RepositoryAnalysisInput


def task(identifier="a", category="feature_addition", title="A feature", description="Add an option"):
    return GeneratedTask(task_id=identifier, title=title, description=description,
                         category=category, acceptance_criteria=["Defined behavior"])


def review():
    return UpstreamReview(CLICK_BASE, CLICK_BASE, "Reviewed API and documentation", True, True)


def test_screen_accepts_documented_review_without_claiming_validation():
    check_batch([task()], base_commit=CLICK_BASE, reviews={"a": review()}, expected_count=1)


@pytest.mark.parametrize("base,reviews", [("0" * 40, {"a": review()}), (CLICK_BASE, {})])
def test_screen_rejects_wrong_base_or_missing_review(base, reviews):
    with pytest.raises(EligibilityError):
        check_batch([task()], base_commit=base, reviews=reviews, expected_count=1)


def test_screen_rejects_bugfix_and_duplicate_title():
    with pytest.raises(EligibilityError):
        check_batch([task(category="bug_fix")], base_commit=CLICK_BASE, reviews={"a": review()}, expected_count=1)
    with pytest.raises(EligibilityError):
        check_batch([task(), task("b", title="A FEATURE", description="Other")], base_commit=CLICK_BASE,
                    reviews={"a": review(), "b": review()}, expected_count=2)


def test_screen_requires_five_by_default():
    with pytest.raises(EligibilityError):
        check_batch([task()], base_commit=CLICK_BASE, reviews={"a": review()})


def test_generation_uses_injected_generator_and_rejects_ineligible_batch():
    class FakeGenerator:
        def generate_tasks(self, analysis, *, max_tasks, categories, require_concrete):
            assert max_tasks == 5
            assert require_concrete
            assert categories == ["feature_addition", "api_evolution"]
            return [task(str(i), title=f"Feature {i}", description=f"Behavior {i}") for i in range(5)]

    analysis = RepositoryAnalysisInput(repository_name="click", repository_path="ignored", commit_sha=CLICK_BASE)
    assert len(generate_candidates(FakeGenerator(), analysis)) == 5

    class BugGenerator(FakeGenerator):
        def generate_tasks(self, *args, **kwargs):
            result = super().generate_tasks(*args, **kwargs)
            result[0].category = "bug_fix"
            return result

    with pytest.raises(EligibilityError):
        generate_candidates(BugGenerator(), analysis)
