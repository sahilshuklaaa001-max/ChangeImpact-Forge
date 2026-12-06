"""Real Docker checks against only reviewed, project-owned test fixtures.

Run explicitly; these checks do not call an LLM or run external repository code.
"""
from pathlib import Path
import difflib
import subprocess

import pytest

from schemas import GeneratedTask
from validation.fixture_demo import run_fixture_demo
from validation.sandbox_runner import SandboxConfig, SandboxRunner
from validation.validator import ThreeStageValidator

FIXTURE = Path(__file__).parent / "fixtures" / "docker_demo"


def test_real_container_hardening_and_credential_exclusion(tmp_path):
    repo = tmp_path / "probe"
    (repo / "tests").mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_text("fictional fixture", encoding="utf-8")
    (repo / ".env").write_text("FICTIONAL=fixture", encoding="utf-8")
    (repo / "credentials.json").write_text("{}", encoding="utf-8")
    (repo / "tests" / "test_container.py").write_text('''
import os
from pathlib import Path
import pytest

def test_pytest_and_non_root():
    assert pytest.__version__
    assert os.getuid() == 65534

def test_network_and_secrets():
    assert set(os.listdir("/sys/class/net")) <= {"lo"}
    assert not Path("/workspace/.env").exists()
    assert not Path("/workspace/.git").exists()
    assert not Path("/workspace/credentials.json").exists()
    assert not any(name in os.environ for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "AWS_SECRET_ACCESS_KEY"))

def test_workspace_is_read_only_and_reports_writable():
    with pytest.raises(OSError):
        Path("/workspace/write_probe").write_text("fixture")
    Path("/reports/permission_probe").write_text("fixture")

def test_resource_limits():
    assert int(Path("/sys/fs/cgroup/memory.max").read_text().strip()) <= 512 * 1024 * 1024
    assert int(Path("/sys/fs/cgroup/pids.max").read_text().strip()) <= 128
    quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
    assert quota != "max" and int(quota) <= int(period)
''', encoding="utf-8")
    result = SandboxRunner().run_pytest(repo)
    assert result.exit_code == 0, result.stderr
    assert len(result.passed_tests) == 4
    assert result.execution_mode == "docker" and "untrusted" in result.disclosure


def test_real_container_timeout_removes_named_container(tmp_path):
    class RecordingRunner(SandboxRunner):
        name = ""
        def build_docker_command(self, *args, **kwargs):
            self.name = kwargs["container_name"]
            return super().build_docker_command(*args, **kwargs)

    repo = tmp_path / "slow"
    repo.mkdir()
    (repo / "test_slow.py").write_text("import time\ndef test_wait():\n    time.sleep(60)\n", encoding="utf-8")
    runner = RecordingRunner(SandboxConfig(timeout_seconds=5))
    result = runner.run_pytest(repo)
    assert result.timed_out and runner.name
    check = subprocess.run(["docker", "ps", "-a", "--filter", f"name=^/{runner.name}$", "--format", "{{.Names}}"], capture_output=True, text=True, timeout=10, check=False)
    assert check.returncode == 0 and runner.name not in check.stdout.splitlines()


def test_real_fixture_three_stage_validation_is_unverified():
    original = (FIXTURE / "shop.py").read_text(encoding="utf-8")
    updated = original.replace("    return amount\n", "    return amount * (1 - rate)\n")
    patch = "\n".join(["diff --git a/shop.py b/shop.py", *difflib.unified_diff(original.splitlines(), updated.splitlines(), fromfile="a/shop.py", tofile="b/shop.py", lineterm="")]) + "\n"
    task = GeneratedTask(task_id="trusted-fixture", title="Fixture", description="Trusted fixture only", category="bug_fix",
                         affected_files=["shop.py"], reference_patch=patch,
                         generated_tests=["from shop import total_after_discount\ndef test_discount():\n    assert total_after_discount(100, 0.1) == 90\n"])
    report = ThreeStageValidator().validate(FIXTURE, task)
    assert report.failed_stage == "report_integrity", report.failure_reason
    assert report.task.status == "rejected"
    assert report.task.validation.baseline == report.task.validation.reference_solution == report.task.validation.reverse_validation == "unverified"
    assert report.stage_results["baseline"].exit_code == 0
    assert report.stage_results["reference_existing"].exit_code == 0
    assert report.stage_results["reference_generated"].exit_code == 0
    assert report.stage_results["reverse_validation"].exit_code == 1


def test_real_trusted_fixture_demo_is_not_benchmark_acceptance():
    result = run_fixture_demo()
    assert result.scope == "trusted_project_fixture_only"
    assert result.baseline == result.reference_existing == result.reference_generated == "observed_pass"
    assert result.reverse == "observed_assertion_failure"
    assert not result.independently_verified and not result.benchmark_export_allowed


def test_demo_refuses_modified_fixture_before_execution(tmp_path, monkeypatch):
    import validation.fixture_demo as demo
    (tmp_path / "tests").mkdir()
    (tmp_path / "shop.py").write_text("altered", encoding="utf-8")
    (tmp_path / "tests" / "test_existing.py").write_bytes((FIXTURE / "tests" / "test_existing.py").read_bytes())
    monkeypatch.setattr(demo, "_FIXTURE", tmp_path)
    with pytest.raises(demo.SandboxError, match="reviewed version"):
        demo.run_fixture_demo()
