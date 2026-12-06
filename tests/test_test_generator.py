import pytest

from generation.test_generator import (
    ProposedTestSuite,
    TestGenerationError,
    TestGenerator,
    extract_test_names,
)
from schemas import AnalyzedFile, GeneratedTask, RepositoryAnalysisInput


class _StubLLMClient:
    def __init__(self, suite: ProposedTestSuite):
        self.suite = suite
        self.calls = []

    def generate_structured(self, system_prompt, user_prompt, response_model, **kwargs):
        self.calls.append((system_prompt, user_prompt, response_model))
        return self.suite


def _sample_analysis() -> RepositoryAnalysisInput:
    return RepositoryAnalysisInput(
        repository_name="shopping-app",
        repository_path="/mock/shopping-app",
        commit_sha="abc123",
        files=[
            AnalyzedFile(
                path="cart.py",
                source_code="class Cart:\n    def __init__(self):\n        self.total = 100.0\n",
            ),
            AnalyzedFile(
                path="checkout.py",
                source_code="from cart import Cart\n\ndef checkout(cart: Cart) -> float:\n    return cart.total\n",
            ),
        ],
        dependencies={"checkout.py": ["cart.py"]},
    )


def _sample_task_with_patch() -> GeneratedTask:
    return GeneratedTask(
        task_id="task_001",
        title="Add coupon discount across cart and checkout",
        description="Support applying a percentage coupon on Cart and checkout.",
        category="feature_addition",
        affected_files=["cart.py", "checkout.py"],
        acceptance_criteria=[
            "Applying 10% coupon reduces checkout total to 90.0",
            "Negative coupon raises ValueError",
        ],
        reference_patch="SECRET_REFERENCE_PATCH_MARKER_DO_NOT_LEAK",
    )


def test_generates_valid_pytest_suite_without_leaking_reference_patch():
    analysis = _sample_analysis()
    task = _sample_task_with_patch()
    suite = ProposedTestSuite(
        rationale="Verify coupon discount, edge cases, and backward compatibility.",
        module_code=(
            "import pytest\n"
            "from cart import Cart\n"
            "from checkout import checkout\n\n"
            "def test_checkout_with_coupon():\n"
            "    c = Cart()\n"
            "    assert checkout(c, coupon_percent=10.0) == 90.0\n\n"
            "def test_invalid_coupon_raises():\n"
            "    c = Cart()\n"
            "    with pytest.raises(ValueError):\n"
            "        checkout(c, coupon_percent=-5.0)\n"
        ),
    )
    stub_llm = _StubLLMClient(suite)
    generator = TestGenerator(stub_llm)

    updated = generator.generate_tests(task, analysis)

    assert task.generated_tests == []
    assert len(updated.generated_tests) == 1
    assert extract_test_names(updated.generated_tests[0]) == [
        "test_checkout_with_coupon",
        "test_invalid_coupon_raises",
    ]
    _, user_prompt, _ = stub_llm.calls[0]
    assert "SECRET_REFERENCE_PATCH_MARKER_DO_NOT_LEAK" not in user_prompt


def test_retries_collection_time_import_with_specific_feedback():
    analysis = RepositoryAnalysisInput(repository_name='click', repository_path='unused', files=[
        AnalyzedFile(path='src/click/example.py', source_code='def existing():\n    return 1\n'),
        AnalyzedFile(path='src/click/other.py', source_code='def other():\n    return 2\n')])
    task = GeneratedTask(task_id='1', title='Feature', description='Behavior', category='feature_addition',
                         affected_files=['src/click/example.py', 'src/click/other.py'], acceptance_criteria=['Works'])
    class Stub:
        prompts = []
        def generate_structured(self, system_prompt, user_prompt, response_model, **kwargs):
            self.prompts.append(user_prompt)
            if len(self.prompts) == 1:
                return ProposedTestSuite(module_code='from click.example import NewFeature\ndef test_feature():\n    assert NewFeature() == 1\n')
            return ProposedTestSuite(module_code='import click.example\ndef test_feature():\n    assert click.example.existing() == 1\n')
    stub = Stub()
    result = TestGenerator(stub).generate_tests(task, analysis, max_attempts=2)
    assert result.generated_tests
    assert 'may fail at collection' in stub.prompts[1]


def test_rejects_invalid_syntax_in_generated_tests():
    generator = TestGenerator(
        _StubLLMClient(ProposedTestSuite(module_code="def test_broken(:\n    pass\n"))
    )
    with pytest.raises(TestGenerationError, match="invalid Python syntax"):
        generator.generate_tests(_sample_task_with_patch(), _sample_analysis())


def test_rejects_missing_test_functions():
    generator = TestGenerator(
        _StubLLMClient(ProposedTestSuite(module_code="from cart import Cart\nx = Cart()\n"))
    )
    with pytest.raises(TestGenerationError, match="no top-level test_"):
        generator.generate_tests(_sample_task_with_patch(), _sample_analysis())


@pytest.mark.parametrize(
    "bad_body",
    [
        "    pass\n",
        "    assert True\n",
        "    assert 1 == 1\n",
    ],
)
def test_rejects_trivial_tests(bad_body):
    code = f"from cart import Cart\n\ndef test_trivial():\n{bad_body}"
    generator = TestGenerator(_StubLLMClient(ProposedTestSuite(module_code=code)))

    with pytest.raises(TestGenerationError, match="meaningful assertion"):
        generator.generate_tests(_sample_task_with_patch(), _sample_analysis())


def test_rejects_tests_not_importing_target_modules():
    code = "def test_unrelated():\n    x = 2 + 2\n    assert x == 4\n"
    generator = TestGenerator(_StubLLMClient(ProposedTestSuite(module_code=code)))

    with pytest.raises(TestGenerationError, match="does not import any module under test"):
        generator.generate_tests(_sample_task_with_patch(), _sample_analysis())
