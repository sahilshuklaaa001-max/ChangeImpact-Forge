"""Run a fixed trusted-fixture demonstration; this is not benchmark validation."""
from dataclasses import asdict, dataclass
import difflib
import hashlib
import json
import os
from pathlib import Path
import tempfile

from schemas import GeneratedTask
from validation.sandbox_runner import SandboxError
from validation.validator import ThreeStageValidator

_ROOT = Path(__file__).resolve().parents[1]
_FIXTURE = _ROOT / "tests" / "fixtures" / "docker_demo"
_EXPECTED = {
    "shop.py": "4ac5f19f4ea27c464aecf44c2838f068da49ec1c4a213944c0a41a9367c6ed9a",
    "tests/test_existing.py": "ea5bb157ed3307e1178bfe5e0d101cf48a8f092b62dda306b0403b822a34cf11",
}


@dataclass(frozen=True)
class FixtureDemoResult:
    scope: str = "trusted_project_fixture_only"
    baseline: str = "observed_pass"
    reference_existing: str = "observed_pass"
    reference_generated: str = "observed_pass"
    reverse: str = "observed_assertion_failure"
    independently_verified: bool = False
    benchmark_export_allowed: bool = False
    disclosure: str = "Fixture demonstration only; container reports are not independent attestations."


def run_fixture_demo() -> FixtureDemoResult:
    """Verify exact fixture bytes, then run only that snapshot and fixed test."""
    if _FIXTURE.is_symlink() or not _FIXTURE.is_dir():
        raise SandboxError("Trusted demonstration fixture is unavailable")
    found = set()
    for directory, dirs, files in os.walk(_FIXTURE, followlinks=False):
        for name in dirs + files:
            path = Path(directory) / name
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                raise SandboxError("Trusted fixture contains a link")
        found.update((Path(directory) / name).relative_to(_FIXTURE).as_posix() for name in files)
    if found != set(_EXPECTED):
        raise SandboxError("Trusted fixture contains missing or additional files")
    source_files = {}
    for relative, expected in _EXPECTED.items():
        data = (_FIXTURE / relative).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != expected:
            raise SandboxError("Trusted fixture content does not match its reviewed version")
        source_files[relative] = data

    temp_parent = _ROOT / "tmp" / "fixture-demo"
    if any(p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction()) for p in (temp_parent.parent, temp_parent)):
        raise SandboxError("Demo temporary directory cannot be a link")
    temp_parent.mkdir(parents=True, exist_ok=True)
    if not temp_parent.resolve().is_relative_to(_ROOT):
        raise SandboxError("Demo temporary directory must remain inside the project")
    with tempfile.TemporaryDirectory(prefix="trusted-", dir=temp_parent) as temporary:
        snapshot = Path(temporary) / "fixture"
        for relative, data in source_files.items():
            destination = snapshot / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        original = source_files["shop.py"].decode("utf-8")
        updated = original.replace("    return amount\n", "    return amount * (1 - rate)\n")
        if updated == original:
            raise SandboxError("Trusted fixture patch could not be prepared")
        patch = "\n".join(["diff --git a/shop.py b/shop.py", *difflib.unified_diff(original.splitlines(), updated.splitlines(), fromfile="a/shop.py", tofile="b/shop.py", lineterm="")]) + "\n"
        task = GeneratedTask(task_id="trusted-fixture", title="Trusted fixture demo", description="Fixed fixture only", category="bug_fix", affected_files=["shop.py"], reference_patch=patch,
                             generated_tests=["from shop import total_after_discount\ndef test_discount():\n    assert total_after_discount(100, 0.1) == 90\n"])
        report = ThreeStageValidator().validate(snapshot, task)
        if report.failed_stage != "report_integrity" or report.task.status != "rejected":
            raise SandboxError("Trusted fixture demonstration did not reach the report-integrity gate")
        results = report.stage_results
        if any(results[name].exit_code != 0 or not results[name].passed_tests for name in ("baseline", "reference_existing", "reference_generated")):
            raise SandboxError("Trusted fixture demonstration had unexpected pass-stage results")
        if results["reverse_validation"].exit_code != 1 or not results["reverse_validation"].failed_tests:
            raise SandboxError("Trusted fixture demonstration had unexpected reverse-stage results")
        return FixtureDemoResult()


if __name__ == "__main__":
    print(json.dumps(asdict(run_fixture_demo()), indent=2))
