"""Mock-only generation and export tests; no generated code is executed."""
import io
import hashlib
import json
import tarfile
from types import SimpleNamespace

import pytest

import compliance.pipeline as pipeline
import compliance.harbor_exporter as harbor_exporter
from compliance.cli import _verify_analysis_snapshot
from compliance.eligibility import CLICK_BASE, EligibilityError
from generation.solution_generator import SolutionGenerationError
from schemas import AnalyzedFile, GeneratedTask, ImpactCandidate, RepositoryAnalysisInput


WORDS = ['orchard', 'library', 'network', 'colours', 'calendar']


def make_task(i):
    word = WORDS[i]
    return GeneratedTask(task_id=f'task_{i}', title=f'{word} feature',
                         description=f'Implement distinct {word} behavior and controls',
                         category='feature_addition', affected_files=['src/click/core.py', 'src/click/utils.py'],
                         acceptance_criteria=[f'{word} works'])


class Candidates:
    def generate_tasks(self, analysis, *, max_tasks, categories, require_concrete):
        assert max_tasks == 5
        assert require_concrete
        return [make_task(i) for i in range(5)]


class Solutions:
    def __init__(self, fail_once=False):
        self.calls = 0
        self.fail_once = fail_once

    def generate_solution(self, task, analysis):
        self.calls += 1
        if self.fail_once:
            self.fail_once = False
            raise SolutionGenerationError('synthetic retry')
        patch = ('--- a/src/click/core.py\n+++ b/src/click/core.py\n@@ -1 +1 @@\n-old\n+new\n'
                 '--- a/src/click/utils.py\n+++ b/src/click/utils.py\n@@ -1 +1 @@\n-old\n+new\n')
        return task.model_copy(update={'reference_patch': patch})


class Tests:
    def generate_tests(self, task, analysis, *, max_attempts):
        assert not task.reference_patch
        assert max_attempts == 1
        return task.model_copy(update={'generated_tests': ['import click\ndef test_feature():\n    assert click is not None\n']})


def prepare():
    analysis = RepositoryAnalysisInput(repository_name='click', repository_path='unused', commit_sha=CLICK_BASE)
    solutions = Solutions(fail_once=True)
    tasks = pipeline.prepare_candidates(analysis, Candidates(), solutions, Tests())
    assert solutions.calls == 6
    return tasks


def reviews_for(tasks):
    return {t.task_id: {'draft_sha256': pipeline.draft_digest(t), 'base_commit': CLICK_BASE,
                        'reviewed_upstream_revision': CLICK_BASE, 'rationale': 'Reviewed upstream API and behavior',
                        'distinct_from_other_tasks': True, 'feature_not_already_available': True,
                        'patch_and_tests_reviewed': True} for t in tasks}


def test_prepare_five_drafts_with_bounded_retry_and_independent_tests():
    tasks = prepare()
    assert len(tasks) == 5
    assert all(t.status == 'pending' and t.validation.baseline == 'not_run' for t in tasks)


def test_generation_stops_after_bounded_failures():
    class BrokenSolutions:
        calls = 0
        def generate_solution(self, task, analysis):
            self.calls += 1
            raise SolutionGenerationError('synthetic failure')
    analysis = RepositoryAnalysisInput(repository_name='click', repository_path='unused', commit_sha=CLICK_BASE)
    broken = BrokenSolutions()
    with pytest.raises(pipeline.PipelineError, match='after 2 attempts'):
        pipeline.prepare_candidates(analysis, Candidates(), broken, Tests(), max_attempts=2)
    assert broken.calls == 2


def test_grounded_specification_generates_unvalidated_draft():
    analysis = RepositoryAnalysisInput(repository_name='click', repository_path='unused', commit_sha=CLICK_BASE,
        files=[AnalyzedFile(path='src/click/core.py', source_code='x = 1\n'),
               AnalyzedFile(path='src/click/utils.py', source_code='y = 2\n')],
        dependencies={'src/click/core.py': ['src/click/utils.py']})
    spec = make_task(0).model_copy(update={'acceptance_criteria': ['feature works', 'default stays unchanged']})
    draft = pipeline.prepare_specifications(analysis, [spec], Solutions(), Tests())[0]
    assert draft.reference_patch and draft.generated_tests
    assert draft.validation.baseline == 'not_run'
    assert not spec.reference_patch and not spec.generated_tests


def test_grounded_specification_rejects_disconnected_or_pregenerated():
    analysis = RepositoryAnalysisInput(repository_name='click', repository_path='unused', commit_sha=CLICK_BASE,
        files=[AnalyzedFile(path='src/click/core.py', source_code='x = 1\n'),
               AnalyzedFile(path='src/click/utils.py', source_code='y = 2\n')], dependencies={})
    spec = make_task(0).model_copy(update={'acceptance_criteria': ['feature works', 'default unchanged']})
    with pytest.raises(pipeline.PipelineError, match='connected'):
        pipeline.prepare_specifications(analysis, [spec], Solutions(), Tests())
    analysis.dependencies = {'src/click/core.py': ['src/click/utils.py']}
    with pytest.raises(pipeline.PipelineError, match='ungenerated'):
        pipeline.prepare_specifications(analysis, [spec.model_copy(update={'reference_patch': 'already generated'})], Solutions(), Tests())
    with pytest.raises(pipeline.PipelineError, match='ungenerated'):
        pipeline.prepare_specifications(analysis, [spec.model_copy(update={'status': 'validated'})], Solutions(), Tests())


def test_manageable_selection_uses_ranked_connected_modules():
    analysis = RepositoryAnalysisInput(repository_name='click', repository_path='unused', commit_sha=CLICK_BASE,
        files=[AnalyzedFile(path='src/click/a.py', source_code='a = 1\n'),
               AnalyzedFile(path='src/click/b.py', source_code='b = 1\n'),
               AnalyzedFile(path='src/click/large.py', source_code='x' * 25000)],
        dependencies={'src/click/a.py': ['src/click/b.py', 'src/click/large.py']},
        impact_candidates=[ImpactCandidate(target_file='src/click/a.py', potentially_affected_files=['src/click/b.py'])])
    result = pipeline.select_manageable_analysis(analysis)
    assert {f.path for f in result.files} == {'src/click/a.py', 'src/click/b.py'}
    assert result.dependencies['src/click/a.py'] == ['src/click/b.py']
    assert len(analysis.files) == 3


def test_model_source_must_be_tracked_and_match_snapshot(tmp_path, monkeypatch):
    content = 'public source\n'
    path = 'src/click/core.py'
    item = SimpleNamespace(path=path, source_code=content)
    raw = SimpleNamespace(modules={'core': SimpleNamespace(path=path, source_sha256=hashlib.sha256(content.encode()).hexdigest())})
    analysis = SimpleNamespace(files=[item])
    monkeypatch.setattr('compliance.cli.subprocess.run', lambda *args, **kwargs: SimpleNamespace(stdout=path + '\0'))
    _verify_analysis_snapshot(tmp_path, raw, analysis)
    item.source_code = 'changed'
    with pytest.raises(ValueError, match='untracked, changed'):
        _verify_analysis_snapshot(tmp_path, raw, analysis)
    item.source_code = content
    monkeypatch.setattr('compliance.cli.subprocess.run', lambda *args, **kwargs: SimpleNamespace(stdout=''))
    with pytest.raises(ValueError, match='untracked, changed'):
        _verify_analysis_snapshot(tmp_path, raw, analysis)


def test_review_is_required_and_bound_to_content(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, 'ROOT', tmp_path)
    tasks = prepare()
    reviews = reviews_for(tasks)
    tasks[0] = tasks[0].model_copy(update={'description': 'changed after review'})
    with pytest.raises(pipeline.PipelineError, match='current digest'):
        pipeline.export_reviewed_batch(tmp_path, tmp_path / 'generated' / 'out', tasks, reviews, ['tests/test_core.py'])
    assert not (tmp_path / 'generated' / 'out').exists()


def test_reviewed_drafts_are_handed_to_injected_exporter(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, 'ROOT', tmp_path)
    tasks = prepare()
    calls = []
    def fake_export(repo, output, fixture, files, *, scope):
        assert scope == 'reviewed-generated-candidate'
        assert (fixture / 'reference.patch').is_file()
        assert '/tests/test_feature.py::test_feature' in (fixture / 'fail_to_pass.json').read_text()
        calls.append(files)
        return output
    paths = pipeline.export_reviewed_batch(tmp_path, tmp_path / 'generated' / 'out', tasks, reviews_for(tasks),
                                           ['tests/test_core.py::test_existing'], exporter=fake_export)
    assert len(paths) == len(calls) == 5


def test_rejects_unreviewed_or_bugfix_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, 'ROOT', tmp_path)
    tasks = prepare()
    reviews = reviews_for(tasks)
    reviews[tasks[0].task_id]['feature_not_already_available'] = False
    with pytest.raises(EligibilityError):
        pipeline.export_reviewed_batch(tmp_path, tmp_path / 'generated' / 'out', tasks, reviews, ['tests/test_core.py'])
    tasks[0] = tasks[0].model_copy(update={'category': 'bug_fix'})
    reviews = reviews_for(tasks)
    with pytest.raises(EligibilityError):
        pipeline.export_reviewed_batch(tmp_path, tmp_path / 'generated' / 'out', tasks, reviews, ['tests/test_core.py'])


def test_mock_generation_through_real_offline_exporter(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, 'ROOT', tmp_path)
    monkeypatch.setattr(harbor_exporter, 'ROOT', tmp_path)
    repo = tmp_path / 'click'
    repo.mkdir()
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode='w') as stream:
        for name in ('src/click/core.py', 'src/click/utils.py'):
            info = tarfile.TarInfo(name)
            data = b'# fixture\n'
            info.size = len(data)
            stream.addfile(info, io.BytesIO(data))
    def fake_git(args, **kwargs):
        command = args[5]
        return SimpleNamespace(stdout=CLICK_BASE.encode() if command == 'rev-parse' else
                               b'' if command == 'status' else archive.getvalue())
    monkeypatch.setattr(harbor_exporter.subprocess, 'run', fake_git)
    tasks = prepare()
    result = pipeline.export_reviewed_batch(repo, tmp_path / 'generated' / 'batch', tasks, reviews_for(tasks),
                                            ['tests/test_core.py::test_existing'])
    assert len(result) == 5
    for package in result:
        assert (package / 'solution/reference.patch').is_file()
        assert 'reviewed-generated-candidate' in (package / 'task.toml').read_text()
        assert json.loads((package / 'tests/pass_to_pass.json').read_text()) == ['tests/test_core.py::test_existing']
