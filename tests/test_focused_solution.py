"""Static checks and bounded feedback; generated source is never executed."""
import pytest

from generation.focused_solution import FocusedEdits, FocusedSolutionGenerator, TextEdit, apply_edits, screen_collection_imports
from generation.solution_generator import SolutionGenerationError
from schemas import AnalyzedFile, GeneratedTask, RepositoryAnalysisInput


def inputs():
    analysis = RepositoryAnalysisInput(repository_name='sample', repository_path='unused', files=[
        AnalyzedFile(path='a.py', source_code='def call(value):\n    return value\n'),
        AnalyzedFile(path='b.py', source_code='def existing():\n    return 1\n')])
    task = GeneratedTask(task_id='1', title='Feature', description='Add behavior', category='feature_addition',
                         affected_files=['a.py', 'b.py'], acceptance_criteria=['Behavior is observable'])
    return task, analysis


def test_exact_edits_preserve_other_content_and_build_patch():
    task, analysis = inputs()
    edits = [TextEdit(path='a.py', old_text='    return value', new_text='    return value + 1'),
             TextEdit(path='b.py', old_text='    return 1', new_text='    return 2')]
    result = apply_edits(task, analysis, edits)
    assert 'diff --git a/a.py b/a.py' in result.reference_patch
    assert 'diff --git a/b.py b/b.py' in result.reference_patch


def test_undefined_name_and_bad_call_are_rejected():
    task, analysis = inputs()
    bad = [TextEdit(path='a.py', old_text='    return value', new_text='    return missing'),
           TextEdit(path='b.py', old_text='    return 1', new_text='    return 2')]
    with pytest.raises(SolutionGenerationError, match='undefined'):
        apply_edits(task, analysis, bad)
    bad[0] = TextEdit(path='a.py', old_text='    return value', new_text='    return call()')
    with pytest.raises(SolutionGenerationError, match='missing required argument'):
        apply_edits(task, analysis, bad)


def test_ambiguous_and_incomplete_edits_fail_closed():
    task, analysis = inputs()
    with pytest.raises(SolutionGenerationError, match='at least two'):
        apply_edits(task, analysis, [TextEdit(path='a.py', old_text='return value', new_text='return 0')])
    with pytest.raises(SolutionGenerationError, match='exactly once'):
        apply_edits(task, analysis, [TextEdit(path='a.py', old_text='missing', new_text='replacement')])


def test_collection_screen_flags_new_top_level_import():
    issues = screen_collection_imports('from click.example import NewFeature\n', {'click.example': 'def existing(): pass\n'})
    assert issues and 'may fail at collection' in issues[0]
    assert not screen_collection_imports('from click.example import existing\n', {'click.example': 'def existing(): pass\n'})


def test_feedback_retries_after_static_failure():
    task, analysis = inputs()
    class Stub:
        calls = []
        def generate_structured(self, system, prompt, model):
            self.calls.append(prompt)
            value = 'missing' if len(self.calls) == 1 else 'value + 1'
            return FocusedEdits(edits=[TextEdit(path='a.py', old_text='    return value', new_text='    return ' + value),
                                       TextEdit(path='b.py', old_text='    return 1', new_text='    return 2')])
    stub = Stub()
    result = FocusedSolutionGenerator(stub).generate_solution(task, analysis, max_attempts=2)
    assert 'undefined' in stub.calls[1]
    assert result.reference_patch
