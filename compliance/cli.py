"""Two-phase CLI: generate drafts, then export only reviewed drafts."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from schemas import GeneratedTask
from .eligibility import CLICK_BASE
from .harbor_exporter import ROOT
from .pipeline import draft_digest, export_reviewed_batch, prepare_candidates, prepare_specifications, select_manageable_analysis


def _batch_path(name: str) -> Path:
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
        raise ValueError('Invalid batch name')
    path = ROOT / 'generated' / 'batches' / name
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, 'is_junction') and part.is_junction()):
            raise ValueError('Linked batch paths are forbidden')
    if not path.resolve().is_relative_to((ROOT / 'generated').resolve()):
        raise ValueError('Batch must remain inside generated/')
    return path


def _checked_repo() -> Path:
    repo = ROOT / 'clones' / 'click'
    if any(part.is_symlink() or (hasattr(part, 'is_junction') and part.is_junction()) for part in (repo, repo.parent)):
        raise ValueError('Linked repository paths are forbidden')
    def git(*args):
        return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()
    if git('rev-parse', 'HEAD') != CLICK_BASE or git('status', '--porcelain'):
        raise ValueError('Click checkout must be clean and at the pinned commit')
    return repo


def _verify_analysis_snapshot(repo: Path, raw_analysis, analysis) -> None:
    """Ensure all source sent to the model came from the tracked snapshot."""
    result = subprocess.run(['git', '-C', str(repo), 'ls-files', '-z'],
                            check=True, capture_output=True, text=True)
    tracked = set(result.stdout.split('\0'))
    fingerprints = {module.path: module.source_sha256 for module in raw_analysis.modules.values()}
    if any(item.path not in tracked or not fingerprints.get(item.path) or
           hashlib.sha256(item.source_code.encode('utf-8')).hexdigest() != fingerprints[item.path]
           for item in analysis.files):
        raise ValueError('Source was untracked, changed, or could not be read completely after analysis')


def _test_examples(repo: Path, raw_analysis, analysis) -> str:
    """Provide small excerpts only from tracked, fingerprint-matched tests."""
    from changeimpact_forge.ingestion.repository import read_source
    tracked = set(subprocess.run(['git', '-C', str(repo), 'ls-files', '-z'],
                                 check=True, capture_output=True, text=True).stdout.split('\0'))
    names = {'test_' + Path(item.path).stem + '.py' for item in analysis.files}
    parts = []
    for module in sorted(raw_analysis.modules.values(), key=lambda m: m.path):
        if not module.path.startswith('tests/') or Path(module.path).name not in names or module.path not in tracked:
            continue
        try:
            source = read_source(repo, module.path, max_bytes=1_000_000)
        except (OSError, UnicodeError, ValueError):
            continue
        if hashlib.sha256(source.encode('utf-8')).hexdigest() != module.source_sha256:
            raise ValueError('Test example changed after analysis')
        parts.append(module.path + '\n' + source[:1500])
        if len(parts) == 2:
            break
    return '\n'.join(parts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    generate = sub.add_parser('generate', help='Generate unvalidated drafts; may incur model charges')
    generate.add_argument('--batch', required=True)
    generate.add_argument('--allow-model-calls', action='store_true', help='Explicitly allow model requests')
    generate.add_argument('--max-attempts', type=int, default=2, choices=range(1, 4))
    generate.add_argument('--specifications', help='Project-local JSON list of grounded, ungenerated task specifications')
    export = sub.add_parser('export', help='Export a fully reviewed batch without executing it')
    export.add_argument('--batch', required=True)
    args = parser.parse_args()
    batch = _batch_path(args.batch)
    repo = _checked_repo()
    if args.command == 'generate':
        if not args.allow_model_calls:
            parser.error('generate requires --allow-model-calls; model requests can incur charges')
        if batch.exists():
            parser.error('batch already exists')
        sys.path.insert(0, str(ROOT / 'src'))
        from changeimpact_forge import analyze_repository
        from main import analysis_to_input
        from generation.llm_client import LLMClient
        from generation.opportunities import GroundedCandidateGenerator, extract_opportunities
        from generation.focused_solution import FocusedSolutionGenerator
        from generation.test_generator import TestGenerator
        raw_analysis = analyze_repository(repo)
        analysis = analysis_to_input(raw_analysis)
        _verify_analysis_snapshot(repo, raw_analysis, analysis)
        _checked_repo()
        specifications = None
        if args.specifications:
            spec_path = Path(args.specifications).absolute()
            if (not spec_path.resolve().is_relative_to(ROOT.resolve()) or not spec_path.is_file()
                    or any(p.is_symlink() or (hasattr(p, 'is_junction') and p.is_junction()) for p in (spec_path, *spec_path.parents) if p != ROOT.parent)
                    or spec_path.stat().st_size > 200_000):
                raise ValueError('Specifications must be a bounded project-local regular file')
            with spec_path.open('rb') as stream:
                spec_bytes = stream.read(200_001)
            if len(spec_bytes) > 200_000:
                raise ValueError('Specifications exceed the size limit')
            data = json.loads(spec_bytes)
            if not isinstance(data, list):
                raise ValueError('Specifications must be a JSON list')
            specifications = [GeneratedTask.model_validate(item) for item in data]
        else:
            analysis = select_manageable_analysis(analysis)
        examples = _test_examples(repo, raw_analysis, analysis)
        opportunities = extract_opportunities(analysis, repo) if specifications is None else []
        if specifications is None and not opportunities:
            raise ValueError('No grounded extension opportunities were found')
        client = LLMClient()
        if specifications is None:
            tasks = prepare_candidates(analysis, GroundedCandidateGenerator(client, opportunities), FocusedSolutionGenerator(client, examples=examples), TestGenerator(client), max_attempts=args.max_attempts)
        else:
            tasks = prepare_specifications(analysis, specifications, FocusedSolutionGenerator(client, examples=examples), TestGenerator(client), max_attempts=args.max_attempts)
        batch.mkdir(parents=True)
        if specifications is not None:
            (batch / 'specifications.json').write_bytes(spec_bytes)
            (batch / 'provenance.json').write_text(json.dumps({'method': 'model-generated-from-provided-specifications', 'base_commit': CLICK_BASE, 'specifications_sha256': hashlib.sha256(spec_bytes).hexdigest()}, indent=2), encoding='utf-8')
        (batch / 'drafts.json').write_text(json.dumps([task.model_dump(mode='json') for task in tasks], indent=2), encoding='utf-8')
        reviews = {task.task_id: {'draft_sha256': draft_digest(task), 'base_commit': CLICK_BASE,
                                  'reviewed_upstream_revision': '', 'rationale': '',
                                  'distinct_from_other_tasks': False, 'feature_not_already_available': False,
                                  'patch_and_tests_reviewed': False} for task in tasks}
        (batch / 'reviews.json').write_text(json.dumps(reviews, indent=2), encoding='utf-8')
        (batch / 'regression_nodes.json').write_text('[]\n', encoding='utf-8')
        print(f'Created {len(tasks)} unvalidated drafts. Review patches, tests, diversity and upstream novelty before export; batch export requires five.')
    else:
        inputs = [batch / name for name in ('drafts.json', 'reviews.json', 'regression_nodes.json')]
        if any(path.is_symlink() or not path.is_file() for path in inputs):
            raise ValueError('Batch input files must exist and not be links')
        tasks = [GeneratedTask.model_validate(item) for item in json.loads(inputs[0].read_text(encoding='utf-8'))]
        reviews = json.loads(inputs[1].read_text(encoding='utf-8'))
        nodes = json.loads(inputs[2].read_text(encoding='utf-8'))
        packages = export_reviewed_batch(repo, batch / 'packages', tasks, reviews, nodes)
        print(f'Exported {len(packages)} reviewed drafts. Harbor execution and validation are not enabled by this command.')


if __name__ == '__main__':
    main()
