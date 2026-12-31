"""Operator-wired OpenAI-compatible provider (honest-unconfigured default).

Points at any OpenAI-compatible ``POST /chat/completions`` endpoint the
OPERATOR has verified as free (e.g. a local inference server or a
provider's genuine free tier). Ships with NO models in the default
roster: without ``MONEYPULATOR_AI_OPENAI_COMPAT_BASE_URL`` + roster
entries it reports UNCONFIGURED and every call fails honestly. No model
IDs are invented here - roster entries come from operator configuration
with their own provenance.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import httpx

from ...errors import AppError, ErrorCode
from ..contracts import (
    CompletionRequest,
    CompletionResult,
    ModelDescriptor,
    ProviderStatus,
    UsageMetadata,
)

if TYPE_CHECKING:
    from ...config import Settings


class OpenAICompatError(AppError):
    def __init__(self, code: str, message: str, *, retry_after: float | None = None):
        details = {"retry_after_seconds": retry_after} if retry_after else None
        super().__init__(
            message,
            code=code,
            http_status=503 if code != ErrorCode.INTERNAL else 500,
            details=details,
        )


class OpenAICompatProvider:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.last_latency_ms: int | None = None

    def status(self) -> ProviderStatus:
        if not self._settings.ai_openai_compat_base_url:
            return ProviderStatus.UNCONFIGURED
        return ProviderStatus.OPERATIONAL

    def probe(self, model: ModelDescriptor) -> None:
        """Active probe: honest - unconfigured raises, configured pings."""
        if not self._settings.ai_openai_compat_base_url:
            raise OpenAICompatError(
                ErrorCode.UNAVAILABLE,
                "no OpenAI-compatible endpoint configured - probe cannot run",
            )
        self.complete(
            model,
            CompletionRequest(
                messages=[{"role": "user", "content": "ping"}],
                timeout_seconds=min(15.0, self._settings.ai_default_timeout_seconds),
            ),
        )

    def complete(
        self, model: ModelDescriptor, request: CompletionRequest
    ) -> CompletionResult:
        base_url = self._settings.ai_openai_compat_base_url
        if not base_url:
            raise OpenAICompatError(
                ErrorCode.UNAVAILABLE,
                "no OpenAI-compatible endpoint configured "
                "(MONEYPULATOR_AI_OPENAI_COMPAT_BASE_URL)",
            )
        api_key = self._settings.ai_openai_compat_api_key
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        body: dict = {
            "model": model.model_id,
            "messages": request.messages,
        }
        if request.max_output_tokens:
            body["max_tokens"] = request.max_output_tokens

        timeout = request.timeout_seconds or self._settings.ai_default_timeout_seconds
        t0 = time.monotonic()
        try:
            response = httpx.post(
                f"{base_url.rstrip('/')}/chat/completions",
                json=body, headers=headers, timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            raise OpenAICompatError(
                ErrorCode.UNAVAILABLE, f"endpoint timed out after {timeout:g}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise OpenAICompatError(
                ErrorCode.PROVIDER_FAILURE, f"endpoint unreachable: {exc}"
            ) from exc
        finally:
            self.last_latency_ms = int((time.monotonic() - t0) * 1000)

        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            raise OpenAICompatError(
                ErrorCode.RATE_LIMITED,
                "endpoint rate limited the request",
                retry_after=float(retry_after) if retry_after else None,
            )
        if response.status_code in (401, 403):
            raise OpenAICompatError(
                ErrorCode.UNAUTHENTICATED, "endpoint rejected the credentials"
            )
        if response.status_code >= 500:
            raise OpenAICompatError(
                ErrorCode.PROVIDER_FAILURE,
                f"endpoint server error {response.status_code}",
            )
        if response.status_code != 200:
            raise OpenAICompatError(
                ErrorCode.PROVIDER_FAILURE,
                f"endpoint returned {response.status_code}: "
                f"{response.text[:200]}",
            )

        try:
            payload = response.json()
            choice = payload["choices"][0]
            text = choice["message"]["content"]
            usage_raw = payload.get("usage") or {}
        except Exception as exc:
            raise OpenAICompatError(
                ErrorCode.PROVIDER_FAILURE, f"malformed endpoint response: {exc}"
            ) from exc
        if not isinstance(text, str) or not text.strip():
            raise OpenAICompatError(
                ErrorCode.PROVIDER_FAILURE, "endpoint returned empty content"
            )
        return CompletionResult(
            text=text,
            provider=model.provider,
            model_id=payload.get("model") or model.model_id,
            usage=UsageMetadata(
                prompt_tokens=usage_raw.get("prompt_tokens"),
                completion_tokens=usage_raw.get("completion_tokens"),
                total_tokens=usage_raw.get("total_tokens"),
                raw=usage_raw,
            ),
            latency_ms=self.last_latency_ms,
            provider_request_id=payload.get("id"),
            finish_reason=choice.get("finish_reason"),
        )
