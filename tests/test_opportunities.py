"""Repository-grounding tests use synthetic source and never execute it."""
from pathlib import Path
from dataclasses import replace

from generation.opportunities import FeatureProposal, FeatureProposals, GroundedCandidateGenerator, extract_opportunities, propose_grounded, screen_proposals
from schemas import AnalyzedFile, ImpactCandidate, RepositoryAnalysisInput


def fixture_analysis(tmp_path: Path):
    tests = tmp_path / 'tests'
    tests.mkdir()
    (tests / 'test_formatting.py').write_text("import click.formatting\ndef test_existing():\n    assert click.formatting.wrap_text('a') == 'a'\n", encoding='utf-8')
    source = "def wrap_text(text, width=78):\n    \"\"\"Wrap text with width.\"\"\"\n    from ._textwrap import TextWrapper\n    return TextWrapper(width).fill(text)\n"
    dep = 'class TextWrapper:\n    pass\n'
    analysis = RepositoryAnalysisInput(repository_name='click', repository_path='unused', files=[
        AnalyzedFile(path='src/click/formatting.py', source_code=source),
        AnalyzedFile(path='src/click/_textwrap.py', source_code=dep)],
        dependencies={'src/click/formatting.py': ['src/click/_textwrap.py']},
        impact_candidates=[ImpactCandidate(target_file='src/click/formatting.py', potentially_affected_files=['src/click/_textwrap.py'])])
    return analysis


def proposal(oid, *, parameter='max_lines', example="click.formatting.wrap_text('a b', max_lines=1)", expected="'a b'"):
    return FeatureProposal(opportunity_id=oid, title='Add an optional line limit', new_parameter=parameter,
                           behavior='Limit returned lines when the new option is supplied.', example_input=example,
                           dependency_change='Add the option to the dependency and forward it.',
                           expected_output=expected, backward_compatibility='Without the option behavior remains unchanged.',
                           acceptance_criteria=['Limit is respected for wrapped output.', 'Default behavior remains unchanged.'])


def test_extracts_api_dependency_and_test_evidence(tmp_path):
    items = extract_opportunities(fixture_analysis(tmp_path), tmp_path)
    assert len(items) == 1
    item = items[0]
    assert item.symbol == 'wrap_text' and 'width' in item.parameters
    assert 'calls imported TextWrapper' in item.dependency_evidence
    assert item.existing_tests[0]['name'] == 'test_existing'


def test_extraction_is_not_tied_to_click_paths(tmp_path):
    analysis = fixture_analysis(tmp_path)
    analysis.files[0].path = 'src/another/formatting.py'
    analysis.files[1].path = 'src/another/_textwrap.py'
    analysis.dependencies = {'src/another/formatting.py': ['src/another/_textwrap.py']}
    analysis.impact_candidates[0].target_file = 'src/another/formatting.py'
    items = extract_opportunities(analysis, tmp_path)
    assert items and items[0].module == 'src/another/formatting.py'


def test_external_import_with_matching_basename_is_not_dependency_evidence(tmp_path):
    analysis = fixture_analysis(tmp_path)
    analysis.files[0].source_code = analysis.files[0].source_code.replace('from ._textwrap', 'from unrelated._textwrap')
    assert not extract_opportunities(analysis, tmp_path)


def test_extracts_public_methods_with_internal_imports(tmp_path):
    analysis = fixture_analysis(tmp_path)
    analysis.files[0].source_code += ("\nclass Formatter:\n"
        "    def write(self, text):\n"
        "        from ._textwrap import TextWrapper\n"
        "        return TextWrapper().fill(text)\n")
    items = extract_opportunities(analysis, tmp_path)
    method = next(item for item in items if item.symbol == 'Formatter.write')
    assert 'calls imported TextWrapper' in method.dependency_evidence
    assert method.id != items[0].id


def test_finds_cross_module_test_evidence(tmp_path):
    analysis = fixture_analysis(tmp_path)
    (tmp_path / 'tests' / 'test_formatting.py').unlink()
    (tmp_path / 'tests' / 'test_integration.py').write_text(
        "def test_shared_api():\n    assert wrap_text('a') == 'a'\n", encoding='utf-8')
    item = extract_opportunities(analysis, tmp_path)[0]
    assert item.existing_tests[0]['name'] == 'test_shared_api'


def test_screen_rejects_existing_parameter_and_nonliteral_examples(tmp_path):
    items = extract_opportunities(fixture_analysis(tmp_path), tmp_path)
    oid = items[0].id
    good = proposal(oid)
    duplicate = proposal(oid, parameter='width', example="wrap_text('a', width=3)")
    vague = proposal(oid, parameter='other', example='wrap_text(text, other=True)', expected='some output')
    contradiction = proposal(oid, parameter='max_lines', example="wrap_text('a b', max_lines=1)", expected='a\nb')
    accepted, rejected = screen_proposals([good, duplicate, vague, contradiction], items)
    assert accepted == [good]
    assert len(rejected) == 3
    assert 'maximum line count' in screen_proposals([contradiction], items)[1][0]


def test_screen_rejects_expected_output_wider_than_example(tmp_path):
    item = extract_opportunities(fixture_analysis(tmp_path), tmp_path)[0]
    candidate = proposal(item.id, parameter='padding', example="wrap_text('a', width=3, padding=True)", expected='a   ')
    assert 'example width' in screen_proposals([candidate], [item])[1][0]


def test_screen_allows_intentionally_unbroken_long_words(tmp_path):
    item = extract_opportunities(fixture_analysis(tmp_path), tmp_path)[0]
    candidate = proposal(item.id, parameter='break_long_words',
                         example="wrap_text('long', width=3, break_long_words=False)", expected='long')
    assert screen_proposals([candidate], [item])[0] == [candidate]


def test_short_proposals_are_screened_before_pipeline_adapter(tmp_path):
    analysis = fixture_analysis(tmp_path)
    items = extract_opportunities(analysis, tmp_path)
    class Stub:
        def generate_structured(self, system, prompt, model):
            assert 'UNTRUSTED DATA' in system and 'dependency_evidence' in prompt
            return FeatureProposals(proposals=[proposal(items[0].id)])
    accepted, rejected = propose_grounded(Stub(), items, count=1)
    assert len(accepted) == 1 and not rejected
    tasks = GroundedCandidateGenerator(Stub(), items).generate_tasks(analysis, max_tasks=1, categories=['feature_addition'], require_concrete=True)
    assert len(tasks) == 1 and tasks[0].affected_files == ['src/click/formatting.py', 'src/click/_textwrap.py']
    assert 'Dependency evidence:' in tasks[0].description and tasks[0].status == 'pending'


def test_proposal_context_prioritizes_distinct_modules(tmp_path):
    import json
    item = extract_opportunities(fixture_analysis(tmp_path), tmp_path)[0]
    second = replace(item, id='second', module='src/click/other.py', symbol='other', existing_tests=())
    same_module = replace(item, id='same', symbol='another')
    class Stub:
        def generate_structured(self, system, prompt, model):
            context = json.loads(prompt.split('\n', 1)[1])
            assert [entry['id'] for entry in context] == [item.id, 'second', 'same']
            return FeatureProposals(proposals=[proposal(item.id)])
    assert len(propose_grounded(Stub(), [item, same_module, second], count=1)[0]) == 1
