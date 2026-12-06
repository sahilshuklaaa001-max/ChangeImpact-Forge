from types import SimpleNamespace

try:
    import httpx2 as httpx
except ImportError:  # pragma: no cover - supports older openai SDKs
    import httpx
import pytest
from openai import APITimeoutError, AuthenticationError, RateLimitError
from pydantic import BaseModel

from config import GEMINI_OPENAI_BASE_URL, PLACEHOLDER_API_KEY, Settings, load_settings
from generation.llm_client import (
    LLMClient,
    LLMClientError,
    LLMConfigurationError,
    LLMTimeoutError,
    LLMValidationError,
)
from schemas import GeneratedTask, RepositoryAnalysisInput


class _SampleReply(BaseModel):
    summary: str
    score: int


def _make_request() -> httpx.Request:
    return httpx.Request("POST", "https://api.openai.com/v1/chat/completions")


def _make_response(status_code: int) -> httpx.Response:
    return httpx.Response(status_code=status_code, request=_make_request())


class _FakeCompletions:
    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.calls = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _fake_client(outcomes):
    completions = _FakeCompletions(outcomes)
    return SimpleNamespace(
        chat=SimpleNamespace(completions=completions),
        beta=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    ), completions


def test_missing_or_placeholder_api_key_raises(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(f"OPENAI_API_KEY={PLACEHOLDER_API_KEY}\n", encoding="utf-8")

    settings = load_settings(env_path=env_file)
    with pytest.raises(LLMConfigurationError):
        LLMClient(settings=settings)


def test_load_settings_reads_env_file(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("OPENAI_MAX_RETRIES", raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "OPENAI_API_KEY=sk-test-123\n"
        "OPENAI_MODEL=gpt-4o-mini\n"
        "OPENAI_TIMEOUT_SECONDS=45\n"
        "OPENAI_MAX_RETRIES=3\n",
        encoding="utf-8",
    )

    settings = load_settings(env_path=env_file)
    assert settings.require_openai_api_key() == "sk-test-123"
    assert settings.openai_model == "gpt-4o-mini"
    assert settings.openai_timeout_seconds == 45.0
    assert settings.openai_max_retries == 3


def test_generate_structured_success():
    parsed = _SampleReply(summary="ok", score=5)
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=parsed, refusal=None, content=None))])
    fake_client, completions = _fake_client([response])

    client = LLMClient(
        settings=Settings(openai_api_key="sk-test", openai_model="gpt-4o-mini", openai_timeout_seconds=30.0, openai_max_retries=2),
        client=fake_client,
        sleep_fn=lambda _: None,
    )
    result = client.generate_structured("sys", "usr", _SampleReply)
    assert result == parsed
    assert completions.calls[0]["model"] == "gpt-4o-mini"
    assert completions.calls[0]["timeout"] == 30.0


def test_retries_transient_rate_limit_then_succeeds():
    sleep_calls = []
    parsed = _SampleReply(summary="recovered", score=9)
    ok_response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=parsed, refusal=None, content=None))])
    rate_limit = RateLimitError("rate limit", response=_make_response(429), body=None)
    fake_client, completions = _fake_client([rate_limit, ok_response])

    client = LLMClient(
        settings=Settings(openai_api_key="sk-test", openai_max_retries=2),
        client=fake_client,
        sleep_fn=sleep_calls.append,
    )
    result = client.generate_structured("sys", "usr", _SampleReply)
    assert result.summary == "recovered"
    assert len(completions.calls) == 2
    assert sleep_calls == [1.0]


def test_timeout_exhausts_retries_and_raises_llm_timeout_error():
    sleep_calls = []
    timeout_err = APITimeoutError(request=_make_request())
    fake_client, completions = _fake_client([timeout_err, timeout_err, timeout_err])

    client = LLMClient(
        settings=Settings(openai_api_key="sk-test", openai_max_retries=2),
        client=fake_client,
        sleep_fn=sleep_calls.append,
    )
    with pytest.raises(LLMTimeoutError):
        client.generate_structured("sys", "usr", _SampleReply)
    assert len(completions.calls) == 3
    assert sleep_calls == [1.0, 2.0]


def test_authentication_error_is_not_retried():
    auth_err = AuthenticationError("invalid key", response=_make_response(401), body=None)
    fake_client, completions = _fake_client([auth_err])

    client = LLMClient(
        settings=Settings(openai_api_key="sk-bad", openai_max_retries=2),
        client=fake_client,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(LLMClientError):
        client.generate_structured("sys", "usr", _SampleReply)
    assert len(completions.calls) == 1


def test_refusal_raises_validation_error_without_retry():
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=None, refusal="cannot comply", content=None))])
    fake_client, completions = _fake_client([response])

    client = LLMClient(
        settings=Settings(openai_api_key="sk-test", openai_max_retries=2),
        client=fake_client,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(LLMValidationError):
        client.generate_structured("sys", "usr", _SampleReply)
    assert len(completions.calls) == 1


def test_provisional_schemas_validate_section_6_contracts():
    analysis = RepositoryAnalysisInput(
        repository_name="shopping-app",
        repository_path="/tmp/shopping-app",
        commit_sha="abc123",
        dependencies={"checkout.py": ["cart.py", "payment.py"]},
    )
    task = GeneratedTask(
        task_id="task_001",
        title="Implement coupon discounts",
        description="Add coupon discount support across cart and checkout.",
        category="feature_addition",
        affected_files=["cart.py", "checkout.py", "payment.py"],
        acceptance_criteria=["Valid coupons apply percentage discount"],
    )
    assert analysis.language == "Python"
    assert task.validation.baseline == "not_run"
    assert task.status == "pending"


def test_load_settings_supports_gemini_key_and_base_url(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=gemini-test-key\n", encoding="utf-8")

    settings = load_settings(env_path=env_file)
    assert settings.require_openai_api_key() == "gemini-test-key"
    assert settings.openai_base_url == GEMINI_OPENAI_BASE_URL
    assert settings.openai_model == "gemini-3.5-flash-lite"


def test_llm_client_passes_base_url_to_openai_sdk(monkeypatch):
    captured = {}

    def _fake_openai(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr("generation.llm_client.OpenAI", _fake_openai)
    settings = Settings(
        openai_api_key="gemini-test-key",
        openai_model="gemini-2.5-flash",
        openai_base_url=GEMINI_OPENAI_BASE_URL,
        openai_timeout_seconds=25.0,
    )
    LLMClient(settings=settings)
    assert captured["api_key"] == "gemini-test-key"
    assert captured["base_url"] == GEMINI_OPENAI_BASE_URL
    assert captured["timeout"] == 25.0
    assert captured["max_retries"] == 0
