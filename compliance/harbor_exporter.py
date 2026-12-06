"""Assemble isolated Harbor packages for explicitly reviewed Click tasks.

Export creates files only; it does not run a task or attest to its novelty,
correctness, or the trustworthiness of verifier results.
"""
from __future__ import annotations

import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile

from .eligibility import CLICK_BASE

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / 'compliance' / 'harbor_templates'


def export_task(repo: Path, output: Path, fixture: Path, changed_files: list[str], *, scope: str = 'reviewed-engineering-fixture') -> Path:
    """Package reviewed local content against a clean, pinned Click snapshot."""
    repo, fixture, output = Path(repo), Path(fixture), Path(output)
    if scope not in {'reviewed-engineering-fixture', 'reviewed-generated-candidate'}:
        raise ValueError('Invalid package scope')
    for path in (repo, fixture, output.parent):
        if not path.resolve().is_relative_to(ROOT) or any(p.is_symlink() for p in (path, *path.parents) if p != ROOT.parent):
            raise ValueError('Paths must remain in the project and not use symlinks')
    if output.exists() or output.is_symlink():
        raise ValueError('Output already exists')
    if not output.resolve().is_relative_to((ROOT / 'generated').resolve()):
        raise ValueError('Output must be inside the ignored generated directory')
    if not changed_files or len(set(changed_files)) != len(changed_files):
        raise ValueError('Changed files must be nonempty and unique')
    for name in changed_files:
        if not re.fullmatch(r'src/click/[A-Za-z0-9_]+\.py', name):
            raise ValueError('Unsafe source artifact')
    def git(*args: str) -> bytes:
        return subprocess.run(['git', '-c', 'core.autocrlf=false', '-C', str(repo), *args], check=True, capture_output=True).stdout
    if git('rev-parse', 'HEAD').decode().strip() != CLICK_BASE or git('status', '--porcelain').strip():
        raise ValueError('Repository must be clean and checked out at the pinned commit')
    data = git('archive', '--format=tar', CLICK_BASE)
    if len(data) > 64 * 1024 * 1024:
        raise ValueError('Repository archive exceeds the limit')
    input_names = ('instruction.md', 'reference.patch', 'test_feature.py', 'pass_to_pass.json', 'fail_to_pass.json')
    if any((fixture / name).is_symlink() or not (fixture / name).is_file() for name in input_names):
        raise ValueError('Task inputs must be regular files')
    payload = {name: (fixture / name).read_bytes() for name in input_names}
    if any(not value.strip() for value in payload.values()):
        raise ValueError('Task inputs cannot be empty')
    patch = payload['reference.patch'].decode('utf-8').replace('\r\n', '\n')
    payload['reference.patch'] = patch.encode('utf-8')
    old_paths = re.findall(r'^--- a/([^\r\n]+)$', patch, re.MULTILINE)
    new_paths = re.findall(r'^\+\+\+ b/([^\r\n]+)$', patch, re.MULTILINE)
    diff_headers = re.findall(r'^diff --git a/([^\s]+) b/([^\s]+)$', patch, re.MULTILINE)
    if (set(old_paths) != set(changed_files) or old_paths != new_paths
            or patch.count('\n--- ') + int(patch.startswith('--- ')) != len(old_paths)
            or patch.count('\n+++ ') != len(new_paths)
            or any(old != new or old not in changed_files for old, new in diff_headers)
            or len(diff_headers) != len(re.findall(r'^diff --git ', patch, re.MULTILINE))
            or re.search(r'^(?:rename |copy |new file mode |deleted file mode |old mode |new mode |GIT binary patch|Binary files )', patch, re.MULTILINE)):
        raise ValueError('Patch must modify only the declared source artifacts')
    for name in ('pass_to_pass.json', 'fail_to_pass.json'):
        values = json.loads(payload[name])
        if not isinstance(values, list) or not values or not all(isinstance(x, str) and x.strip() and '..' not in x and (x.startswith('tests/') or x.startswith('/tests/')) for x in values):
            raise ValueError('Test selectors must be a nonempty list of strings')
    output.mkdir(parents=True)
    env, solution, tests = (output / name for name in ('environment', 'solution', 'tests'))
    for path in (env, solution, tests):
        path.mkdir()
    source = env / 'source'
    source.mkdir()
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as archive:
        for item in archive:
            name = PurePosixPath(item.name)
            if name.is_absolute() or '..' in name.parts or not (item.isfile() or item.isdir()):
                raise ValueError('Unsafe repository archive entry')
            if any(p.lower() == '.git' or p.lower().startswith('.env') for p in name.parts):
                continue
            archive.extract(item, source, filter='data')
    if any(not (source / name).is_file() for name in changed_files):
        raise ValueError('Source artifact not found in base snapshot')
    (output / 'instruction.md').write_bytes(payload['instruction.md'])
    (solution / 'reference.patch').write_bytes(payload['reference.patch'])
    (solution / 'solve.sh').write_text('#!/bin/sh\nset -eu\ncd /workspace\ngit apply /solution/reference.patch\n', encoding='utf-8', newline='\n')
    for name in ('test_feature.py', 'pass_to_pass.json', 'fail_to_pass.json'):
        (tests / name).write_bytes(payload[name])
    for name in ('test.sh', 'verify.py'):
        (tests / name).write_bytes((TEMPLATES / name).read_bytes())
    (env / 'Dockerfile').write_text('FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7\nRUN apt-get update && apt-get install -y --no-install-recommends git less && rm -rf /var/lib/apt/lists/*\nRUN python -m pip install --no-cache-dir pytest==9.2.0\nCOPY source/ /workspace/\nRUN chown -R 65534:65534 /workspace\nWORKDIR /workspace\nUSER 65534:65534\n', encoding='utf-8', newline='\n')
    (env / 'docker-compose.yaml').write_text('services:\n  main:\n    user: "0:0"\n    command: ["sh", "-c", "mkdir -p /logs/agent /logs/artifacts /logs/verifier && chmod 777 /logs/agent /logs/artifacts && chmod 700 /logs/verifier && exec sleep infinity"]\n    read_only: true\n    security_opt:\n      - no-new-privileges:true\n    cap_drop:\n      - ALL\n    cap_add:\n      - SETUID\n      - SETGID\n      - CHOWN\n      - DAC_OVERRIDE\n      - FOWNER\n    pids_limit: 256\n    tmpfs:\n      - /tmp\n      - /tests:exec\n      - /solution:exec\n      - /logs\n    volumes:\n      - /workspace\n', encoding='utf-8', newline='\n')
    artifacts = json.dumps(['/workspace/' + name for name in changed_files])
    config = ('schema_version = "1.4"\nartifacts = ' + artifacts + '\n\n'
              '[metadata]\nscope = "' + scope + '"\n'
              'base_commit = "' + CLICK_BASE + '"\n\n'
              '[agent]\nuser = "65534"\ntimeout_sec = 120\n\n'
              '[verifier]\nenvironment_mode = "separate"\nuser = "root"\ntimeout_sec = 240\n\n'
              '[environment]\nnetwork_mode = "no-network"\ncpus = 2\nmemory_mb = 1024\n')
    (output / 'task.toml').write_text(config, encoding='utf-8', newline='\n')
    return output
