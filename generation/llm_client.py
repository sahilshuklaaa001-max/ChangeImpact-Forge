"""Reusable OpenAI LLM client with structured outputs, timeouts, and retries."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, TypeVar

from openai import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    OpenAI,
    PermissionDeniedError,
    RateLimitError,
)
from pydantic import BaseModel, ValidationError

from config import Settings, load_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMClientError(RuntimeError):
    """Base error raised by LLMClient."""


class LLMConfigurationError(LLMClientError):
    """Raised when required LLM credentials or settings are missing/invalid."""


class LLMTimeoutError(LLMClientError):
    """Raised when LLM requests exhaust timeout/retry budget."""


class LLMValidationError(LLMClientError):
    """Raised when an LLM response cannot be parsed into the target schema."""


def _is_retryable_api_error(exc: Exception) -> bool:
    if isinstance(exc, (AuthenticationError, PermissionDeniedError, BadRequestError)):
        return False
    if isinstance(exc, (APITimeoutError, RateLimitError, APIConnectionError, InternalServerError)):
        return True
    if isinstance(exc, APIStatusError):
        return exc.status_code == 429 or exc.status_code >= 500
    return False


class LLMClient:
    """Thin, reusable OpenAI client with structured output and controlled retries."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings or load_settings()
        self._sleep = sleep_fn
        if client is not None:
            self._client = client
        else:
            try:
                api_key = self.settings.require_openai_api_key()
            except ValueError as exc:
                raise LLMConfigurationError(str(exc)) from exc
            # Disable SDK-level retries so our controlled retry policy governs backoff.
            client_kwargs: dict[str, Any] = {
                "api_key": api_key,
                "timeout": self.settings.openai_timeout_seconds,
                "max_retries": 0,
            }
            if self.settings.openai_base_url:
                client_kwargs["base_url"] = self.settings.openai_base_url
            self._client = OpenAI(**client_kwargs)

    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        *,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> T:
        """Send prompts and parse the response into a Pydantic model."""
        target_model = model or self.settings.openai_model
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        def _invoke() -> T:
            parse_fn = getattr(self._client.chat.completions, "parse", None)
            if parse_fn is None:
                parse_fn = self._client.beta.chat.completions.parse
            response = parse_fn(
                model=target_model,
                messages=messages,
                response_format=response_model,
                temperature=temperature,
                timeout=self.settings.openai_timeout_seconds,
            )
            return self._extract_parsed_model(response, response_model)

        return self._call_with_retries(_invoke, target_model=target_model)

    def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> str:
        """Send prompts and return non-empty text output."""
        target_model = model or self.settings.openai_model
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        def _invoke() -> str:
            response = self._client.chat.completions.create(
                model=target_model,
                messages=messages,
                temperature=temperature,
                timeout=self.settings.openai_timeout_seconds,
            )
            if not response.choices:
                raise LLMValidationError("OpenAI returned no choices.")
            content = (response.choices[0].message.content or "").strip()
            if not content:
                raise LLMValidationError("OpenAI returned an empty text response.")
            return content

        return self._call_with_retries(_invoke, target_model=target_model)

    @staticmethod
    def _extract_parsed_model(response: Any, response_model: type[T]) -> T:
        if not getattr(response, "choices", None):
            raise LLMValidationError("OpenAI returned no choices.")
        message = response.choices[0].message
        refusal = getattr(message, "refusal", None)
        if refusal:
            raise LLMValidationError(f"Model refused structured request: {refusal}")

        parsed = getattr(message, "parsed", None)
        if isinstance(parsed, response_model):
            return parsed
        if parsed is not None:
            return response_model.model_validate(parsed)

        content = getattr(message, "content", None)
        if isinstance(content, str) and content.strip():
            try:
                return response_model.model_validate_json(content)
            except ValidationError as exc:
                raise LLMValidationError(f"Structured JSON validation failed: {exc}") from exc

        raise LLMValidationError("OpenAI response did not include parsed structured output.")

    def _call_with_retries(self, operation: Callable[[], T], *, target_model: str) -> T:
        max_attempts = self.settings.openai_max_retries + 1
        last_error: Exception | None = None

        for attempt in range(1, max_attempts + 1):
            try:
                return operation()
            except LLMValidationError:
                raise
            except (APITimeoutError, TimeoutError) as exc:
                last_error = exc
                logger.warning(
                    "LLM request timed out (model=%s, attempt=%d/%d).",
                    target_model,
                    attempt,
                    max_attempts,
                )
            except APIError as exc:
                if not _is_retryable_api_error(exc):
                    raise LLMClientError(f"OpenAI request failed: {type(exc).__name__}: {exc}") from exc
                last_error = exc
                logger.warning(
                    "Retryable OpenAI error %s (model=%s, attempt=%d/%d).",
                    type(exc).__name__,
                    target_model,
                    attempt,
                    max_attempts,
                )

            if attempt < max_attempts:
                backoff = min(8.0, float(2 ** (attempt - 1)))
                self._sleep(backoff)

        if isinstance(last_error, (APITimeoutError, TimeoutError)):
            raise LLMTimeoutError(
                f"OpenAI request timed out after {max_attempts} attempt(s)."
            ) from last_error
        raise LLMClientError(
            f"OpenAI request failed after {max_attempts} attempt(s): {last_error}"
        ) from last_error
