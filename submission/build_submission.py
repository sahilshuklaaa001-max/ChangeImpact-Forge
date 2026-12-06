"""Build reproducible archives from the existing reviewed Harbor packages.

This never executes package contents. Run only against project-owned packages.
"""
from pathlib import Path
import hashlib
import json
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compliance.harbor_exporter import export_task
ITEMS = [
    ('01-padding', 'codex-pad-lines', 'codex-pad-lines', 'codex-pad-nop', 'codex-pad-oracle'),
    ('02-options', 'codex-reject-repeated-option-v2', 'codex-reject-repeated-option', 'codex-option-nop-v2', 'codex-option-oracle-v2'),
    ('03-context', 'codex-context-mapping', 'codex-context-mapping', 'codex-context-nop', 'codex-context-oracle'),
    ('04-completion', 'codex-choice-substring-v2', 'codex-choice-substring', 'codex-choice-nop-v2', 'codex-choice-oracle-v2'),
    ('05-errors', 'codex-aligned-errors', 'codex-aligned-errors', 'codex-errors-nop', 'codex-errors-oracle'),
]
REQUIRED = ('instruction.md', 'task.toml', 'environment/Dockerfile', 'environment/source/LICENSE.txt',
            'solution/solve.sh', 'solution/reference.patch', 'tests/test.sh', 'tests/verify.py',
            'tests/test_feature.py', 'tests/fail_to_pass.json', 'tests/pass_to_pass.json')


def safe_log(text: str) -> str:
    text = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', text)
    text = re.sub(r'(?i)[A-Z]:\\[^\s\"\']+', '[LOCAL_PATH]', text)
    text = re.sub(r'(?i)(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,})', '[REDACTED]', text)
    return '\n'.join(line.rstrip() for line in text.splitlines()).rstrip('\n') + '\n'


def main():
    destination = ROOT / 'submission'
    package_dir = destination / 'packages'
    evidence_dir = destination / 'evidence'
    package_dir.mkdir(parents=True, exist_ok=True)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for label, package_name, fixture_name, nop, oracle in ITEMS:
        package = ROOT / 'generated' / 'harbor' / package_name
        fixture = ROOT / 'fixtures' / 'harbor' / fixture_name
        if not package.exists():
            patch = (fixture / 'reference.patch').read_text(encoding='utf-8')
            changed = re.findall(r'^--- a/([^\r\n]+)$', patch, re.MULTILINE)
            package.parent.mkdir(parents=True, exist_ok=True)
            export_task(ROOT / 'clones' / 'click', package, fixture, changed)
        if any(not (package / p).is_file() for p in REQUIRED):
            raise ValueError(f'Missing required package item: {label}')
        if any(p.is_symlink() for p in package.rglob('*')):
            raise ValueError(f'Symlink in package: {label}')
        evidence = json.loads((fixture / 'validation-evidence.json').read_text(encoding='utf-8'))
        locations = {'instruction.md': 'instruction.md', 'reference.patch': 'solution/reference.patch',
                     'test_feature.py': 'tests/test_feature.py', 'pass_to_pass.json': 'tests/pass_to_pass.json',
                     'fail_to_pass.json': 'tests/fail_to_pass.json'}
        for name, target in locations.items():
            content = (fixture / name).read_bytes().replace(b'\r\n', b'\n')
            if (hashlib.sha256(content).hexdigest() != evidence['inputs_sha256'][name]
                    or content != (package / target).read_bytes().replace(b'\r\n', b'\n')):
                raise ValueError(f'Package input mismatch: {label} {name}')
        archive_path = package_dir / f'{label}.zip'
        with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in sorted(p for p in package.rglob('*') if p.is_file()):
                relative = path.relative_to(package)
                if any(p.lower() == '.git' or p.lower().startswith('.env') for p in relative.parts):
                    raise ValueError(f'Forbidden content: {relative}')
                info = zipfile.ZipInfo(relative.as_posix(), (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (0o755 if relative.name in {'solve.sh', 'test.sh'} else 0o644) << 16
                content = path.read_bytes()
                if relative.as_posix() in {'instruction.md', 'solution/reference.patch', 'tests/test_feature.py', 'tests/pass_to_pass.json', 'tests/fail_to_pass.json'}:
                    content = content.replace(b'\r\n', b'\n')
                archive.writestr(info, content, compresslevel=9)
        entry = {'task': label, 'generation_method': 'codex-assisted', 'base_commit': evidence['base_commit'],
                 'package': f'packages/{label}.zip', 'sha256': hashlib.sha256(archive_path.read_bytes()).hexdigest(), 'runs': {}}
        for agent, job, expected in [('nop', nop, 0.0), ('oracle', oracle, 1.0)]:
            run = evidence['runs'][agent]
            if run['reward'] != expected:
                raise ValueError(f'Unexpected reward: {label} {agent}')
            jobdir = ROOT / 'outputs' / 'harbor' / job
            target = evidence_dir / label / agent
            target.mkdir(parents=True, exist_ok=True)
            candidates = list(jobdir.glob('*/verifier'))
            if candidates:
                verifier = candidates[0]
                if (json.loads((verifier / 'outcomes.json').read_text(encoding='utf-8')) != run['outcomes']
                        or hashlib.sha256((jobdir / 'result.json').read_bytes()).hexdigest() != run['result_sha256']):
                    raise ValueError(f'Evidence mismatch: {label} {agent}')
                for name in ('outcomes.json', 'feature.log', 'regression.log', 'reward.txt'):
                    text = (verifier / name).read_text(encoding='utf-8', errors='replace')
                    (target / name).write_text(safe_log(text), encoding='utf-8', newline='\n')
            elif (not all((target / n).is_file() for n in ('outcomes.json', 'feature.log', 'regression.log', 'reward.txt'))
                  or json.loads((target / 'outcomes.json').read_text(encoding='utf-8')) != run['outcomes']):
                raise ValueError(f'Missing saved evidence: {label} {agent}')
            entry['runs'][agent] = {'reward': run['reward'], 'outcomes': run['outcomes'], 'evidence': f'evidence/{label}/{agent}'}
        manifest.append(entry)
    (destination / 'manifest.json').write_text(json.dumps({'scope': 'reviewed-fixture-not-adversarial-attestation', 'tasks': manifest}, indent=2)+'\n', encoding='utf-8', newline='\n')
    print(f'Prepared {len(manifest)} packages and sanitized verifier logs.')


if __name__ == '__main__':
    main()
