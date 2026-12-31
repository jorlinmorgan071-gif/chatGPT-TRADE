"""Z.ai CLI provider adapter (verified free inference path).

Shells out to the environment's official ``z-ai`` CLI (backed by
z-ai-web-dev-sdk), which provides keyless, non-billed inference inside
this deployment environment. Both roster models were observed live via
this exact interface. The adapter is honest about availability: if the
CLI binary is missing, status is UNAVAILABLE and every call fails with
a classified error - never a fabricated response.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from ...common import utcnow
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

#: Re-check CLI presence at most this often.
_PRESENCE_CACHE_S = 30.0


class ZAICLIError(AppError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(
            message, code=code, http_status=503 if code != ErrorCode.INTERNAL else 500
        )


class ZAICLIProvider:
    """Sync adapter over the ``z-ai chat`` / ``z-ai vision`` CLI."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._cli_path: str | None = None
        self._checked_at: float = 0.0
        self.last_latency_ms: int | None = None
        self.last_success_at: float | None = None

    # ------------------------------------------------------------------ #
    # Status
    # ------------------------------------------------------------------ #

    def status(self) -> ProviderStatus:
        cli = shutil.which("z-ai")
        if cli is None:
            return ProviderStatus.UNAVAILABLE
        return ProviderStatus.OPERATIONAL

    # ------------------------------------------------------------------ #
    # Completion
    # ------------------------------------------------------------------ #

    def complete(
        self, model: ModelDescriptor, request: CompletionRequest
    ) -> CompletionResult:
        """Run one completion. Raises ZAICLIError with a classified code."""
        import time

        cli = shutil.which("z-ai")
        if cli is None:
            raise ZAICLIError(
                ErrorCode.UNAVAILABLE,
                "z-ai CLI not found on PATH; this provider is unavailable",
            )

        # Assemble the prompt from the message list: system messages go to
        # --system, the rest are rendered as an explicit transcript.
        system_parts = [m["content"] for m in request.messages if m["role"] == "system"]
        convo = [
            m for m in request.messages if m["role"] in {"user", "assistant", "tool"}
        ]
        prompt = self._render_transcript(convo)

        command: list[str] = [cli]
        capabilities = set(model.capabilities)
        if "vision" in capabilities:
            command.append("vision")
        else:
            command.append("chat")
        command += ["--prompt", prompt]
        if system_parts:
            command += ["--system", "\n".join(system_parts)]

        timeout = request.timeout_seconds or self._settings.ai_default_timeout_seconds
        out_file = Path(self._settings.ai_work_dir) / f"zai-{utcnow().timestamp()}.json"
        out_file.parent.mkdir(parents=True, exist_ok=True)
        command += ["--output", str(out_file)]

        utcnow()
        t0 = time.monotonic()
        try:
            completed = subprocess.run(  # noqa: S603 - fixed binary, fixed args
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise ZAICLIError(
                ErrorCode.UNAVAILABLE,
                f"z-ai CLI timed out after {timeout:g}s",
            ) from exc
        finally:
            latency_ms = int((time.monotonic() - t0) * 1000)
            self.last_latency_ms = latency_ms

        if completed.returncode != 0 or not out_file.exists():
            stderr = (completed.stderr or completed.stdout or "").strip()[-400:]
            code = self._classify_stderr(stderr)
            raise ZAICLIError(code, f"z-ai CLI failed: {stderr or 'no output'}")

        try:
            payload = json.loads(out_file.read_text())
        except json.JSONDecodeError as exc:
            raise ZAICLIError(
                ErrorCode.PROVIDER_FAILURE, f"z-ai CLI returned invalid JSON: {exc}"
            ) from exc
        finally:
            out_file.unlink(missing_ok=True)

        return self._parse_response(payload, model, latency_ms)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    @staticmethod
    def _render_transcript(messages: list[dict[str, str]]) -> str:
        if not messages:
            raise ZAICLIError(
                ErrorCode.VALIDATION_FAILED, "no non-system messages to send"
            )
        lines = []
        for message in messages:
            role = message["role"].upper()
            lines.append(f"[{role}]\n{message['content']}")
        return "\n\n".join(lines)

    @staticmethod
    def _classify_stderr(stderr: str) -> str:
        lowered = stderr.lower()
        # Found by live testing: the real 429 body says "Too many
        # requests" without the word "rate" - classify honestly.
        if (
            "429" in lowered
            or "too many requests" in lowered
            or ("rate" in lowered and "limit" in lowered)
        ):
            return ErrorCode.RATE_LIMITED
        if "timeout" in lowered or "timed out" in lowered:
            return ErrorCode.UNAVAILABLE
        if "auth" in lowered or "401" in lowered or "403" in lowered:
            return ErrorCode.UNAUTHENTICATED
        if "network" in lowered or "connect" in lowered:
            return ErrorCode.PROVIDER_FAILURE
        return ErrorCode.PROVIDER_FAILURE

    @staticmethod
    def _parse_response(
        payload: dict, model: ModelDescriptor, latency_ms: int
    ) -> CompletionResult:
        choices = payload.get("choices") or []
        if not choices:
            raise ZAICLIError(
                ErrorCode.PROVIDER_FAILURE, "z-ai CLI response had no choices"
            )
        message = choices[0].get("message") or {}
        text = message.get("content")
        if not isinstance(text, str) or not text.strip():
            raise ZAICLIError(
                ErrorCode.PROVIDER_FAILURE, "z-ai CLI response had empty content"
            )
        usage_raw = payload.get("usage") or {}
        usage = UsageMetadata(
            prompt_tokens=usage_raw.get("prompt_tokens"),
            completion_tokens=usage_raw.get("completion_tokens"),
            total_tokens=usage_raw.get("total_tokens"),
            raw=usage_raw,
        )
        return CompletionResult(
            text=text,
            provider=model.provider,
            model_id=payload.get("model") or model.model_id,
            usage=usage,
            latency_ms=latency_ms,
            provider_request_id=payload.get("request_id"),
            finish_reason=choices[0].get("finish_reason"),
        )
