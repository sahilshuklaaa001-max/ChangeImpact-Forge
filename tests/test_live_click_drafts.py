"""Mocked draft integration; no model or repository code is executed."""
from dataclasses import replace
from pathlib import Path

import pytest

from changeimpact_forge import analyze_repository
from changeimpact_forge.dashboard.live_drafts import generate_click_draft, local_endpoint
from compliance.eligibility import CLICK_BASE
from schemas import AnalyzedFile, RepositoryAnalysisInput

FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'shopping'


@pytest.mark.parametrize('url', ['https://127.0.0.1:1234/v1', 'http://localhost:1234/v1',
                                  'http://127.0.0.1:1234/v1?x=1', 'http://user@127.0.0.1:1234/v1',
                                  'http://example.com:1234/v1'])
def test_only_explicit_loopback_endpoints(url):
    with pytest.raises(ValueError):
        local_endpoint(url)


def test_loopback_endpoint_canonicalization():
    assert local_endpoint('http://127.0.0.1:1234/v1/') == 'http://127.0.0.1:1234/v1'


def test_sdk_accepts_non_proxy_non_redirecting_transport():
    from openai import DefaultHttpxClient, OpenAI
    transport = DefaultHttpxClient(trust_env=False, follow_redirects=False)
    try:
        client = OpenAI(api_key='local-only', base_url='http://127.0.0.1:1234/v1', http_client=transport)
        assert not transport.follow_redirects and not transport.trust_env
        assert client.base_url.host == '127.0.0.1'
    finally:
        transport.close()


def test_draft_only_workflow_with_mocked_generators(tmp_path, monkeypatch):
    import compliance.cli as cli
    import changeimpact_forge
    import main
    import generation.focused_solution as solutions
    import generation.test_generator as tests
    result = analyze_repository(FIXTURE)
    candidate = next(c.module for c in result.candidates if result.graph.out_degree(c.module))
    dependency = next(iter(result.graph.successors(candidate)))
    paths = ['src/click/a.py', 'src/click/b.py']
    result.repository = replace(result.repository, root=tmp_path, commit_sha=CLICK_BASE)
    for name, path in zip((candidate, dependency), paths):
        result.modules[name] = replace(result.modules[name], path=path)
    analysis = RepositoryAnalysisInput(repository_name='click', repository_path='unused', commit_sha=CLICK_BASE,
        files=[AnalyzedFile(path=p, source_code='x = 1\n') for p in paths], dependencies={paths[0]: [paths[1]]})
    monkeypatch.setattr(cli, '_checked_repo', lambda: tmp_path)
    monkeypatch.setattr(cli, '_verify_analysis_snapshot', lambda *a: None)
    monkeypatch.setattr(cli, '_test_examples', lambda *a: '')
    monkeypatch.setattr(changeimpact_forge, 'analyze_repository', lambda *a: result)
    monkeypatch.setattr(main, 'analysis_to_input', lambda *a: analysis)
    class Solution:
        def __init__(self, *a, **kw): pass
        def generate_solution(self, task, analysis):
            patch = ''.join(f'--- a/{p}\n+++ b/{p}\n@@ -1 +1 @@\n-x\n+y\n' for p in paths)
            return task.model_copy(update={'reference_patch': patch})
    class Tests:
        def __init__(self, *a, **kw): pass
        def generate_tests(self, task, analysis, **kw):
            assert not task.reference_patch
            return task.model_copy(update={'generated_tests': ['import click\ndef test_feature():\n    assert click is not None\n']})
    monkeypatch.setattr(solutions, 'FocusedSolutionGenerator', Solution)
    monkeypatch.setattr(tests, 'TestGenerator', Tests)
    draft = generate_click_draft(result, candidate, dependency, 'A new feature',
        'Add a concrete backwards compatible feature behavior.', ['First measurable criterion', 'Second measurable criterion'],
        'http://127.0.0.1:1234/v1', 'local-model', client_factory=lambda *a: object())
    assert draft.status == 'pending' and draft.validation.baseline == 'not_run'
    assert draft.reference_patch and draft.generated_tests
    with pytest.raises(ValueError, match='ranked'):
        generate_click_draft(result, 'missing', dependency, 'A new feature',
            'Add a concrete backwards compatible feature behavior.', ['First measurable criterion', 'Second measurable criterion'],
            'http://127.0.0.1:1234/v1', 'local-model', client_factory=lambda *a: object())
    result.repository = replace(result.repository, commit_sha='wrong')
    with pytest.raises(ValueError, match='pinned Click'):
        generate_click_draft(result, candidate, dependency, 'A new feature',
            'Add a concrete backwards compatible feature behavior.', ['First measurable criterion', 'Second measurable criterion'],
            'http://127.0.0.1:1234/v1', 'local-model', client_factory=lambda *a: pytest.fail('must fail before model access'))
