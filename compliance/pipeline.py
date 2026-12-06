"""Generate reviewable Click candidates and export only reviewed drafts.

This module never executes generated code or calls Harbor. Model access occurs
only through the explicitly supplied generator objects.
"""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import re
from typing import Callable

from generation.solution_generator import SolutionGenerationError
from generation.focused_solution import screen_collection_imports
from generation.test_generator import TestGenerationError, validate_test_module
from schemas import GeneratedTask, RepositoryAnalysisInput, ValidationSummary

from .eligibility import CLICK_BASE, EligibilityError, UpstreamReview, check_batch
from .generation import generate_candidates
from .harbor_exporter import ROOT, export_task


class PipelineError(RuntimeError):
    """A candidate or review did not meet the fail-closed requirements."""


def select_manageable_analysis(analysis: RepositoryAnalysisInput, *, max_modules: int = 10,
                               max_source_chars: int = 24000) -> RepositoryAnalysisInput:
    """Keep a ranked, connected subset whose complete source fits local context."""
    if max_modules < 2 or max_source_chars < 1:
        raise ValueError('Invalid selection limits')
    files = {f.path: f for f in analysis.files}
    eligible = {path for path, f in files.items() if path.startswith('src/click/')
                and not path.endswith('/__init__.py') and 0 < len(f.source_code) <= max_source_chars}
    chosen: list[str] = []
    for candidate in analysis.impact_candidates:
        first = candidate.target_file
        if first not in eligible:
            continue
        for second in analysis.dependencies.get(first, []):
            if second not in eligible or second == first:
                continue
            additions = [p for p in (first, second) if p not in chosen]
            if len(chosen) + len(additions) <= max_modules:
                chosen.extend(additions)
    if len(chosen) < 2:
        raise PipelineError('No manageable connected modules are available')
    selected = set(chosen)
    return analysis.model_copy(update={
        'files': [files[path] for path in chosen],
        'dependencies': {p: [q for q in analysis.dependencies.get(p, []) if q in selected] for p in chosen},
        'impact_candidates': [c.model_copy(update={'potentially_affected_files': [p for p in c.potentially_affected_files if p in selected]})
                              for c in analysis.impact_candidates if c.target_file in selected],
    })


def _changed_files(task: GeneratedTask) -> list[str]:
    paths = re.findall(r'^--- a/(src/click/[A-Za-z0-9_]+\.py)\r?$', task.reference_patch, re.MULTILINE)
    if len(paths) < 2 or len(paths) != len(set(paths)) or not set(paths) <= set(task.affected_files):
        raise PipelineError('Reference patch must modify at least two declared Click modules')
    return paths


def _feature_names(task: GeneratedTask) -> list[str]:
    if len(task.generated_tests) != 1:
        raise PipelineError('Exactly one independent feature-test module is required')
    code = task.generated_tests[0]
    if len(code.encode('utf-8')) > 200_000:
        raise PipelineError('Feature-test module exceeds the size limit')
    names = validate_test_module(code, task.affected_files)
    tree = ast.parse(code)
    if len(names) != len(set(names)) or any(isinstance(n, ast.AsyncFunctionDef) and n.name.startswith('test_') for n in tree.body):
        raise PipelineError('Feature tests must be uniquely named synchronous functions')
    return names


def _distinct(tasks: list[GeneratedTask]) -> None:
    """Conservative lexical screen; human semantic review remains mandatory."""
    tokens = [set(re.findall(r'[a-z0-9]+', (t.title + ' ' + t.description).casefold())) for t in tasks]
    for i, first in enumerate(tokens):
        for second in tokens[:i]:
            if first and second and len(first & second) / len(first | second) >= 0.8:
                raise PipelineError('Candidates are too similar for automatic screening')


def prepare_candidates(analysis: RepositoryAnalysisInput, candidate_generator, solution_generator,
                       test_generator, *, max_attempts: int = 2) -> list[GeneratedTask]:
    """Build exactly five unvalidated drafts with bounded generation retries."""
    if not 1 <= max_attempts <= 3:
        raise ValueError('max_attempts must be between 1 and 3')
    proposals = generate_candidates(candidate_generator, analysis)
    _distinct(proposals)
    return _generate_drafts(analysis, proposals, solution_generator, test_generator, max_attempts=max_attempts)


def prepare_specifications(analysis: RepositoryAnalysisInput, proposals: list[GeneratedTask], solution_generator,
                           test_generator, *, max_attempts: int = 2) -> list[GeneratedTask]:
    """Turn grounded feature specifications into unvalidated drafts using injected generators."""
    if analysis.commit_sha != CLICK_BASE or analysis.repository_name.casefold() != 'click':
        raise PipelineError('Specifications require the pinned Click base')
    if not proposals or len(proposals) > 5 or not 1 <= max_attempts <= 3:
        raise PipelineError('Provide one to five specifications and one to three attempts')
    identifiers = set()
    available = {f.path for f in analysis.files}
    for proposal in proposals:
        paths = proposal.affected_files
        if (proposal.category not in {'feature_addition', 'api_evolution'} or not proposal.task_id.strip()
                or not proposal.title.strip() or not proposal.description.strip()
                or len(proposal.acceptance_criteria) < 2 or not all(c.strip() for c in proposal.acceptance_criteria)
                or proposal.reference_patch or proposal.generated_tests or proposal.task_id in identifiers
                or proposal.status != 'pending' or proposal.validation != ValidationSummary() or proposal.repair_attempts != 0
                or len(paths) != 2 or len(set(paths)) != 2 or not set(paths) <= available
                or not any(b in analysis.dependencies.get(a, []) for a, b in (paths, paths[::-1]))):
            raise PipelineError('Specification must describe an ungenerated feature over two connected analyzed modules')
        identifiers.add(proposal.task_id)
    _distinct(proposals)
    drafts = _generate_drafts(analysis, proposals, solution_generator, test_generator, max_attempts=max_attempts)
    return [draft.model_copy(update={'status': 'pending', 'validation': ValidationSummary(), 'repair_attempts': 0}) for draft in drafts]


def _generate_drafts(analysis, proposals, solution_generator, test_generator, *, max_attempts):
    drafts = []
    for proposal in proposals:
        for attempt in range(max_attempts):
            try:
                solution = solution_generator.generate_solution(proposal, analysis)
                if len(solution.reference_patch.encode('utf-8')) > 500_000:
                    raise PipelineError('Reference patch exceeds the size limit')
                _changed_files(solution)
                # The test generator receives the task API object but its prompt
                # builder is designed to omit the reference patch.
                without_patch = proposal.model_copy(update={'reference_patch': ''})
                tested = test_generator.generate_tests(without_patch, analysis, max_attempts=1)
                draft = solution.model_copy(update={'generated_tests': tested.generated_tests})
                _feature_names(draft)
                base_modules = {('click' if f.path == 'src/click/__init__.py' else 'click.' + Path(f.path).stem): f.source_code
                                for f in analysis.files if f.path.startswith('src/click/')}
                collection_issues = screen_collection_imports(draft.generated_tests[0], base_modules)
                if collection_issues:
                    raise PipelineError('; '.join(collection_issues))
                drafts.append(draft)
                break
            except (SolutionGenerationError, TestGenerationError, PipelineError, SyntaxError) as exc:
                if attempt + 1 == max_attempts:
                    raise PipelineError(f'Candidate {proposal.task_id} failed generation after {max_attempts} attempts') from exc
    return drafts


def draft_digest(task: GeneratedTask) -> str:
    """Bind a human review to all serialized task fields and their bytes."""
    content = json.dumps(task.model_dump(mode='json'), sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(content.encode('utf-8')).hexdigest()


def export_reviewed_batch(repo: Path, output: Path, tasks: list[GeneratedTask],
                          reviews: dict[str, dict], regression_nodes: list[str],
                          *, exporter: Callable = export_task) -> list[Path]:
    """Export exactly five drafts after review; no execution or validation occurs."""
    if not regression_nodes or any(not isinstance(x, str) or not x.startswith('tests/') or '..' in x for x in regression_nodes):
        raise PipelineError('Reviewed regression test selectors are required')
    if len(set(regression_nodes)) != len(regression_nodes):
        raise PipelineError('Duplicate regression test selectors')
    _distinct(tasks)
    verified_reviews = {}
    for task in tasks:
        review = reviews.get(task.task_id, {})
        if review.get('draft_sha256') != draft_digest(task) or review.get('patch_and_tests_reviewed') is not True:
            raise PipelineError('Patch and tests must be reviewed at their current digest')
        try:
            verified_reviews[task.task_id] = UpstreamReview(
                base_commit=review['base_commit'], reviewed_upstream_revision=review['reviewed_upstream_revision'],
                rationale=review['rationale'], distinct_from_other_tasks=review['distinct_from_other_tasks'] is True,
                feature_not_already_available=review['feature_not_already_available'] is True)
        except (KeyError, TypeError) as exc:
            raise PipelineError('Incomplete review record') from exc
        _changed_files(task)
        _feature_names(task)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', task.task_id):
            raise PipelineError('Unsafe task identifier')
    check_batch(tasks, base_commit=CLICK_BASE, reviews=verified_reviews)
    output = Path(output)
    if not output.resolve().is_relative_to((ROOT / 'generated').resolve()) or output.exists() or output.is_symlink():
        raise PipelineError('Output must be a new directory in generated/')
    if any(p.is_symlink() or (hasattr(p, 'is_junction') and p.is_junction()) for p in (output, *output.parents) if p != ROOT.parent):
        raise PipelineError('Linked output paths are forbidden')
    output.mkdir(parents=True)
    packages = []
    for task in tasks:
        files = _changed_files(task)
        tests = _feature_names(task)
        fixture = output / ('draft-' + task.task_id)
        fixture.mkdir()
        instruction = '# ' + task.title + '\n\n' + task.description + '\n\n## Acceptance criteria\n' + ''.join('- ' + c + '\n' for c in task.acceptance_criteria)
        for name, content in {
            'instruction.md': instruction,
            'reference.patch': task.reference_patch,
            'test_feature.py': task.generated_tests[0],
            'pass_to_pass.json': json.dumps(regression_nodes, indent=2),
            'fail_to_pass.json': json.dumps(['/tests/test_feature.py::' + name for name in tests], indent=2),
        }.items():
            (fixture / name).write_text(content, encoding='utf-8', newline='\n')
        packages.append(exporter(Path(repo), output / task.task_id, fixture, files, scope='reviewed-generated-candidate'))
    return packages
