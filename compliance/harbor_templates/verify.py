"""Verifier for reviewed fixtures; results are not adversarial attestations."""
import json
import os
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

LOGS = Path('/logs/verifier')
LOGS.mkdir(parents=True, exist_ok=True)
os.chmod(LOGS, 0o700)
os.chmod('/tests', 0o755)
for path in Path('/tests').iterdir():
    if path.is_file():
        os.chmod(path, 0o644)
ENV = {'PATH': '/usr/local/bin:/usr/bin:/bin', 'HOME': '/tmp',
       'PYTHONPATH': '/workspace/src', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
       'PYTHONDONTWRITEBYTECODE': '1'}


def run(name, targets):
    xml = '/tmp/' + name + '.xml'
    cmd = ['python', '-m', 'pytest', '-v', '-p', 'no:cacheprovider',
           '-c', '/workspace/pyproject.toml', '--junitxml=' + xml, *targets]
    result = subprocess.run(cmd, cwd='/workspace', env=ENV, capture_output=True,
                            text=True, timeout=180, user=65534, group=65534)
    (LOGS / (name + '.log')).write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    root = ET.parse(xml).getroot()
    cases = root.findall('.//testcase')
    outcome = {'passed': 0, 'failed': 0, 'skipped': 0, 'errors': 0}
    for case in cases:
        if case.find('error') is not None:
            outcome['errors'] += 1
        elif case.find('failure') is not None:
            outcome['failed'] += 1
        elif case.find('skipped') is not None:
            outcome['skipped'] += 1
        else:
            outcome['passed'] += 1
    return result.returncode, outcome


def main():
    # The immutable verifier image supplies the regression tests. Only source
    # files declared as artifacts are transferred from the agent environment.
    selectors = json.loads(Path('/tests/pass_to_pass.json').read_text())
    feature = json.loads(Path('/tests/fail_to_pass.json').read_text())
    if not selectors or not feature or any(not isinstance(x, str) or not x for x in selectors + feature):
        raise ValueError('Empty or invalid test selectors')
    regression_code, regression = run('regression', selectors)
    feature_code, feature_result = run('feature', feature)
    evidence = {'regression': regression, 'regression_exit': regression_code,
                'feature': feature_result, 'feature_exit': feature_code,
                'scope': 'reviewed_fixture_only_not_adversarial_attestation'}
    (LOGS / 'outcomes.json').write_text(json.dumps(evidence, indent=2) + '\n')
    if regression_code != 0 or regression['failed'] or regression['errors'] or regression['skipped'] or not regression['passed']:
        raise RuntimeError('Regression suite did not pass')
    if feature_result['errors'] or feature_result['skipped'] or not sum(feature_result.values()):
        raise RuntimeError('Feature suite has errors, skips or no tests')
    if feature_code == 0 and not feature_result['failed']:
        reward = '1.0'
    elif feature_code == 1 and feature_result['failed'] and not feature_result['passed']:
        reward = '0.0'
    else:
        raise RuntimeError('Feature outcome is not an accepted nop or oracle result')
    (LOGS / 'reward.txt').write_text(reward + '\n')


if __name__ == '__main__':
    main()
