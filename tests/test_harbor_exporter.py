"""Offline package-assembly checks; no repository code is executed."""
import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import compliance.harbor_exporter as exporter


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(exporter, 'ROOT', tmp_path)
    repo = tmp_path / 'repo'
    fixture = tmp_path / 'fixture'
    repo.mkdir()
    fixture.mkdir()
    for name, value in {'instruction.md': 'Do work', 'reference.patch': '--- a/src/click/utils.py\n+++ b/src/click/utils.py\n@@ -1 +1 @@\n-old\n+new\n--- a/src/click/termui.py\n+++ b/src/click/termui.py\n@@ -1 +1 @@\n-old\n+new\n',
                        'test_feature.py': 'def test_it(): pass',
                        'pass_to_pass.json': json.dumps(['tests/test_old.py::test_old']),
                        'fail_to_pass.json': json.dumps(['/tests/test_feature.py::test_it'])}.items():
        (fixture / name).write_text(value, encoding='utf-8')
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode='w') as stream:
        for name in ('src/click/utils.py', 'src/click/termui.py'):
            info = tarfile.TarInfo(name)
            data = b'# source\n'
            info.size = len(data)
            stream.addfile(info, io.BytesIO(data))
    def fake_run(args, **kwargs):
        command = args[5]
        return SimpleNamespace(stdout=(exporter.CLICK_BASE.encode() if command == 'rev-parse' else
                                       b'' if command == 'status' else archive.getvalue()))
    monkeypatch.setattr(exporter.subprocess, 'run', fake_run)
    return repo, fixture, tmp_path / 'generated' / 'task'


def test_exports_complete_separate_verifier_package(inputs):
    repo, fixture, output = inputs
    result = exporter.export_task(repo, output, fixture, ['src/click/utils.py', 'src/click/termui.py'])
    for name in ('instruction.md', 'task.toml', 'solution/solve.sh', 'solution/reference.patch',
                 'tests/test.sh', 'tests/verify.py', 'tests/test_feature.py',
                 'tests/fail_to_pass.json', 'tests/pass_to_pass.json', 'environment/Dockerfile',
                 'environment/docker-compose.yaml'):
        assert (result / name).is_file()
    config = (result / 'task.toml').read_text()
    assert 'environment_mode = "separate"' in config
    assert 'network_mode = "no-network"' in config
    assert '/workspace/src/click/utils.py' in config
    assert not (result / 'environment/source/.git').exists()


def test_rejects_unsafe_paths_and_overwrite(inputs):
    repo, fixture, output = inputs
    with pytest.raises(ValueError):
        exporter.export_task(repo, output, fixture, ['../../secret.py'])
    exporter.export_task(repo, output, fixture, ['src/click/utils.py', 'src/click/termui.py'])
    with pytest.raises(ValueError):
        exporter.export_task(repo, output, fixture, ['src/click/utils.py', 'src/click/termui.py'])


def test_rejects_empty_test_list(inputs):
    repo, fixture, output = inputs
    (fixture / 'fail_to_pass.json').write_text('[]')
    with pytest.raises(ValueError):
        exporter.export_task(repo, output, fixture, ['src/click/utils.py', 'src/click/termui.py'])


def test_rejects_patch_target_mismatch_and_external_selector(inputs):
    repo, fixture, output = inputs
    with pytest.raises(ValueError, match='declared source artifacts'):
        exporter.export_task(repo, output, fixture, ['src/click/utils.py'])
    (fixture / 'fail_to_pass.json').write_text(json.dumps(['/tests/../../secret']))
    with pytest.raises(ValueError, match='selectors'):
        exporter.export_task(repo, output, fixture, ['src/click/utils.py', 'src/click/termui.py'])


def test_rejects_additional_undeclared_diff_header(inputs):
    repo, fixture, output = inputs
    with (fixture / 'reference.patch').open('a', encoding='utf-8') as patch:
        patch.write('diff --git a/secret b/secret\n')
    with pytest.raises(ValueError, match='declared source artifacts'):
        exporter.export_task(repo, output, fixture, ['src/click/utils.py', 'src/click/termui.py'])
