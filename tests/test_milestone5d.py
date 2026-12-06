"""Mocked backend checks; no container, generated code, or LLM is executed."""
from pathlib import Path
from types import SimpleNamespace
import subprocess

import pytest

from schemas import GeneratedTask
from validation.regression_checker import detect_regressions
from validation.sandbox_runner import PytestRunResult, SandboxConfig, SandboxError, SandboxRunner, _copy_repo_to_workspace, _git_workspace_env, _prepare_workspace_permissions, _safe_extra_file, parse_junit_xml
from validation.validator import ThreeStageValidator, _is_behavioral_reverse_failure


def outcome(*, passed=(), failed=(), errors=(), skipped=(), exit_code=0, details=None):
    return PytestRunResult(exit_code=exit_code, stdout="", stderr="", timed_out=False, duration_seconds=0,
                           passed_tests=set(passed), failed_tests=set(failed), error_tests=set(errors),
                           skipped_tests=set(skipped), failure_details=details or {})


def test_baseline_requires_at_least_one_passing_test():
    validator = ThreeStageValidator()
    assert not validator._is_baseline_healthy(outcome(skipped=["t"]))
    assert not validator._is_baseline_healthy(outcome())
    assert validator._is_baseline_healthy(outcome(passed=["t"]))


@pytest.mark.parametrize("post,expected", [(outcome(skipped=["t"]), "skipped_after_patch"), (outcome(), "missing_after_patch"), (outcome(failed=["t"], exit_code=1), "t")])
def test_passing_baseline_tests_must_keep_passing(post, expected):
    report = detect_regressions(outcome(passed=["t"]), post)
    assert report.has_regressions and any(expected in item for item in report.regressed_tests)


def test_reverse_requires_reference_passing_test_and_assertion_failure():
    assertion = outcome(failed=["t"], exit_code=1, details={"t": ("AssertionError", "")})
    assert _is_behavioral_reverse_failure(assertion, {"t"})[0]
    assert not _is_behavioral_reverse_failure(assertion, {"unrelated"})[0]
    for kind in ("Unknown", "RuntimeError", "ImportError"):
        failure = outcome(failed=["t"], exit_code=1, details={"t": (kind, "")})
        assert not _is_behavioral_reverse_failure(failure, {"t"})[0]
    assert not _is_behavioral_reverse_failure(outcome(errors=["t"], exit_code=1), {"t"})[0]


def test_untrusted_reports_never_produce_accepted_task(tmp_path):
    class FakeRunner:
        def __init__(self):
            self.results = iter([outcome(passed=["old"]), outcome(passed=["old"]),
                                 outcome(passed=["new"]),
                                 outcome(failed=["new"], exit_code=1, details={"new": ("AssertionError", "")})])
        def run_pytest(self, *args, **kwargs):
            return next(self.results)
    task = GeneratedTask(task_id="fixture", title="Fixture", description="Fixture", category="bug_fix",
                         reference_patch="fixture patch", generated_tests=["fixture tests"])
    report = ThreeStageValidator(runner=FakeRunner()).validate(tmp_path, task)
    assert report.task.status == "rejected" and report.failed_stage == "report_integrity"
    assert report.task.validation.baseline == report.task.validation.reference_solution == report.task.validation.reverse_validation == "unverified"
    assert "untrusted" in report.disclosure.lower()


def test_generated_test_path_does_not_overwrite_existing(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_changeimpact_generated.py").write_text("existing")
    assert ThreeStageValidator._choose_generated_test_path(tmp_path) == "tests/test_changeimpact_generated_1.py"


def test_copy_excludes_sensitive_names_and_refuses_recognized_credentials(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    (source / "module.py").write_text("value = 1\n")
    for name in (".env", ".env.local", "credentials.json", "private.key", "config.toml"):
        (source / name).write_text("fixture")
    (source / ".git").mkdir()
    (source / ".git" / "config").write_text("fixture")
    _copy_repo_to_workspace(source, target)
    assert (target / "module.py").is_file()
    assert not any((target / name).exists() for name in (".env", ".env.local", ".git", "credentials.json", "private.key", "config.toml"))
    (source / "unsafe.py").write_text("key = '" + "sk-" + "A" * 24 + "'\n")
    with pytest.raises(SandboxError, match="Credential-like"):
        _copy_repo_to_workspace(source, tmp_path / "second")


def test_report_symlink_and_oversize_rejected(tmp_path, monkeypatch):
    report = tmp_path / "report.xml"
    report.write_bytes(b"x" * 2_000_001)
    with pytest.raises(SandboxError, match="size"):
        parse_junit_xml(report)
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == report or original(path))
    with pytest.raises(SandboxError, match="symlink"):
        parse_junit_xml(report)


def test_docker_command_is_offline_and_nonroot(tmp_path):
    cmd = SandboxRunner().build_docker_command(tmp_path, tmp_path, container_name="cif-test")
    assert "--pull=never" in cmd and "--network=none" in cmd and "--user=65534:65534" in cmd
    assert cmd[cmd.index("--name") + 1] == "cif-test"
    assert SandboxConfig().docker_image.startswith("changeimpact-forge-sandbox:")


def test_git_patch_environment_does_not_inherit_repo_or_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_DIR", "fixture")
    monkeypatch.setenv("OPENAI_API_KEY", "FICTIONAL")
    env = _git_workspace_env(tmp_path / "repo")
    assert "GIT_DIR" not in env and "OPENAI_API_KEY" not in env
    assert env["GIT_CEILING_DIRECTORIES"] == str(tmp_path)


@pytest.mark.parametrize("unsafe", ["../outside.py", "/absolute.py", "C:/outside.py", "..\\outside.py"])
def test_extra_file_path_cannot_escape_workspace(tmp_path, unsafe):
    with pytest.raises(SandboxError):
        _safe_extra_file(tmp_path, unsafe)


def test_extra_file_cannot_overwrite_existing(tmp_path):
    (tmp_path / "existing.py").write_text("fixture")
    with pytest.raises(SandboxError):
        _safe_extra_file(tmp_path, "existing.py")


def test_copied_workspace_is_prepared_for_nonroot(tmp_path, monkeypatch):
    source = tmp_path / "module.py"
    source.write_text("fixture")
    calls = []
    monkeypatch.setattr(Path, "chmod", lambda path, mode: calls.append((path, mode)))
    _prepare_workspace_permissions(tmp_path)
    assert (tmp_path, 0o755) in calls
    assert any(path == source and mode in (0o644, 0o755) for path, mode in calls)


def test_timeout_forces_container_removal(tmp_path, monkeypatch):
    calls = []
    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1] == "run":
            raise subprocess.TimeoutExpired(cmd, 1)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(subprocess, "run", fake_run)
    result = SandboxRunner()._execute_docker(cmd=["docker", "run", "--name", "cif-test"], cwd=tmp_path, report_file=tmp_path / "missing.xml")
    assert result.timed_out and calls[-1] == ["docker", "rm", "-f", "cif-test"]
    assert "untrusted" in result.disclosure


def test_timeout_cleanup_failure_is_not_silenced(tmp_path, monkeypatch):
    def fake_run(cmd, **kwargs):
        if cmd[1] == "run":
            raise subprocess.TimeoutExpired(cmd, 1)
        return subprocess.CompletedProcess(cmd, 1, "", "daemon unavailable")
    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(SandboxError, match="cleanup"):
        SandboxRunner()._execute_docker(cmd=["docker", "run", "--name", "cif-test"], cwd=tmp_path, report_file=tmp_path / "missing.xml")


@pytest.mark.parametrize("fixture_status", ["accepted", "rejected"])
def test_multi_task_progress_is_valid_and_monotonic(monkeypatch, tmp_path, fixture_status):
    import main
    tasks = [GeneratedTask(task_id=f"fixture_{i}", title="Fixture", description="Fixture", category="bug_fix") for i in range(3)]
    monkeypatch.setattr(main, "analyze_repository", lambda path: SimpleNamespace(repository=SimpleNamespace(root=tmp_path)))
    monkeypatch.setattr(main, "analysis_to_input", lambda analysis: SimpleNamespace(files=[], repository_name="fixture", commit_sha=None))
    monkeypatch.setattr(main, "TaskGenerator", lambda client: SimpleNamespace(generate_tasks=lambda *a, **k: tasks))
    monkeypatch.setattr(main, "SolutionGenerator", lambda client: SimpleNamespace(generate_solution=lambda task, analysis: task))
    monkeypatch.setattr(main, "TestGenerator", lambda client: SimpleNamespace(generate_tests=lambda task, analysis: task))
    monkeypatch.setattr(main, "RepairAgent", lambda *a, **k: SimpleNamespace(validate_and_repair=lambda root, task, analysis: SimpleNamespace(task=task.model_copy(update={"status": fixture_status}), failure_reason="fixture")))
    monkeypatch.setattr(main, "BenchmarkExporter", lambda: SimpleNamespace(export_challenge=lambda *a, **k: tmp_path / "simulated-export"))
    events = []
    main.run_pipeline(tmp_path, llm_client=object(), sandbox_runner=object(), on_progress=events.append)
    percentages = [event.progress_percent for event in events]
    assert percentages == sorted(percentages) and all(0 <= number <= 100 for number in percentages)
    assert percentages[-1] == 100
