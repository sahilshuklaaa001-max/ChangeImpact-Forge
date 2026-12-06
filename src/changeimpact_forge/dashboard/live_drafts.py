"""Pinned Click, local-endpoint draft generation; never executes generated code."""
from __future__ import annotations

import re
from urllib.parse import urlsplit


def local_endpoint(url: str) -> str:
    """Allow only an explicit IPv4 loopback OpenAI-compatible endpoint."""
    parsed = urlsplit(url)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError('Invalid local endpoint') from exc
    if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not port
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path.rstrip('/') != '/v1'):
        raise ValueError('Endpoint must be http://127.0.0.1:PORT/v1')
    return f'http://127.0.0.1:{port}/v1'


def generate_click_draft(displayed, candidate_id, dependency_id, title, description, criteria,
                         endpoint, model, *, client_factory=None):
    """Generate one unvalidated draft; caller must explicitly initiate the call.

    The selected modules must still match a freshly checked, clean pinned snapshot.
    No code execution, export, review approval or validation occurs here.
    """
    endpoint = local_endpoint(endpoint)
    if not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,128}', model):
        raise ValueError('Provide a valid local model name')
    if not (8 <= len(title.strip()) <= 150 and 30 <= len(description.strip()) <= 4000
            and 2 <= len(criteria) <= 8 and all(10 <= len(c.strip()) <= 500 for c in criteria)):
        raise ValueError('Provide a concrete title, specification and at least two acceptance criteria')
    from compliance.cli import _checked_repo, _verify_analysis_snapshot, _test_examples
    from compliance.eligibility import CLICK_BASE
    from compliance.pipeline import prepare_specifications
    from changeimpact_forge import analyze_repository
    from main import analysis_to_input
    from schemas import GeneratedTask
    from generation.focused_solution import FocusedSolutionGenerator
    from generation.test_generator import TestGenerator

    repo = _checked_repo()
    if displayed.repository.root.resolve() != repo.resolve() or displayed.repository.commit_sha != CLICK_BASE:
        raise ValueError('Analyze the pinned Click checkout before generating')
    if candidate_id not in {candidate.module for candidate in displayed.candidates}:
        raise ValueError('Select a ranked impact candidate')
    if candidate_id not in displayed.graph or dependency_id not in displayed.graph:
        raise ValueError('Select two analyzed modules')
    if not (displayed.graph.has_edge(candidate_id, dependency_id) or displayed.graph.has_edge(dependency_id, candidate_id)):
        raise ValueError('Select a directly connected module')
    raw = analyze_repository(repo)
    analysis = analysis_to_input(raw)
    _verify_analysis_snapshot(repo, raw, analysis)
    _checked_repo()
    for module in (candidate_id, dependency_id):
        if (module not in raw.modules or module not in displayed.modules
                or raw.modules[module].source_sha256 != displayed.modules[module].source_sha256):
            raise ValueError('Analysis changed; analyze the pinned checkout again')
    paths = [raw.modules[name].path for name in (candidate_id, dependency_id)]
    files = {f.path: f for f in analysis.files}
    if (any(path not in files or len(files[path].source_code) > 24000 for path in paths)
            or sum(len(files[path].source_code.encode('utf-8')) for path in paths) > 96000):
        raise ValueError('Selected source files exceed the focused generator limit')
    analysis = analysis.model_copy(update={
        'files': [files[path] for path in paths],
        'dependencies': {path: [dep for dep in analysis.dependencies.get(path, []) if dep in paths] for path in paths},
    })
    transport = None
    if client_factory is None:
        from openai import DefaultHttpxClient, OpenAI
        from config import Settings
        from generation.llm_client import LLMClient
        settings = Settings(openai_api_key='local-only', openai_base_url=endpoint,
                            openai_model=model, openai_timeout_seconds=180, openai_max_retries=0)
        transport = DefaultHttpxClient(trust_env=False, follow_redirects=False)
        client = LLMClient(settings=settings, client=OpenAI(api_key='local-only', base_url=endpoint,
                            timeout=180, max_retries=0, http_client=transport))
    else:
        client = client_factory(endpoint, model)
    spec = GeneratedTask(task_id='dashboard_draft', title=title.strip(), description=description.strip(),
                         category='feature_addition', affected_files=paths,
                         acceptance_criteria=[c.strip() for c in criteria])
    try:
        examples = _test_examples(repo, raw, analysis)
        drafts = prepare_specifications(analysis, [spec], FocusedSolutionGenerator(client, examples=examples),
                                        TestGenerator(client), max_attempts=1)
    finally:
        if transport is not None:
            transport.close()
    _checked_repo()
    return drafts[0]
