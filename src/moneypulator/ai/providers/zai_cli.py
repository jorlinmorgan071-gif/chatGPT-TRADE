"""Z.ai CLI provider adapter (verified free inference path).

Shells out to the environment's official ``z-ai`` CLI (backed by
z-ai-web-dev-sdk), which provides keyless, non-billed inference inside
this deployment environment. Both roster models were observed live via
this exact interface. The adapter is honest about availability: if the
CLI binary is missing, status is UNAVAILABLE and every call fails with a
classified error - never a fabricated response.

Process lifecycle hardening (Mission 05 §1):

- the subprocess runs in its own session (``start_new_session=True``);
  on timeout the WHOLE process group is force-killed (the CLI is a bun
  binary that may spawn children) and reaped before raising
  ``ai_timeout`` - no orphans, no zombies;
- cancellation of the calling request cannot interrupt a sync handler,
  so wall-clock time is bounded by the per-turn timeout instead - the
  kill above makes that bound real;
- the CLI's JSON output file is read with a hard size cap; larger or
  non-dict/truncated output is classified ``ai_invalid_response`` and
  NEVER parsed wholesale into memory;
- the subprocess receives a minimal, explicitly allowlisted
  environment: platform secrets (secret key, credentials) are
  structurally never inherited, and no secret is ever placed in
  argv (only user/model content is);
- stderr is classified, never logged wholesale;
- every temporary output file is removed on every path (success,
  failure, timeout) and names include pid+uuid so concurrent calls can
  never collide.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from ...errors import AppError, ErrorCode
from ..contracts import (
    AIErrorCode,
    CompletionRequest,
    CompletionResult,
    ModelDescriptor,
    ProviderStatus,
    UsageMetadata,
)

if TYPE_CHECKING:
    from ...config import Settings

#: Re-check CLI presence at most this often (which() is not free).
_PRESENCE_CACHE_S = 30.0

#: Hard cap on the CLI's JSON output file: larger output is rejected as
#: invalid rather than read into memory (adversarial/runaway protection).
_OUTPUT_CAP_BYTES = 2 * 1024 * 1024

#: The subprocess env is an explicit allowlist - nothing else is
#: inherited. The bun-based CLI needs PATH/HOME and locale only; every
#: MONEYPULATOR_* secret stays out by construction.
_ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TERM",
    "TMPDIR",
    "BUN_INSTALL",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
)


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
        import time

        now = time.monotonic()
        if self._cli_path is None or (now - self._checked_at) > _PRESENCE_CACHE_S:
            self._cli_path = shutil.which("z-ai")
            self._checked_at = now
        if self._cli_path is None:
            return ProviderStatus.UNAVAILABLE
        return ProviderStatus.OPERATIONAL

    def probe(self, model: ModelDescriptor) -> None:
        """One minimal REAL request (quota-bounded by the router's cooldown).

        Raises the same classified errors as real completions - a probe
        never fabricates health.
        """
        self.complete(
            model,
            CompletionRequest(
                messages=[{"role": "user", "content": "ping"}],
                timeout_seconds=min(15.0, self._settings.ai_default_timeout_seconds),
            ),
        )

    # ------------------------------------------------------------------ #
    # Completion
    # ------------------------------------------------------------------ #

    def complete(
        self, model: ModelDescriptor, request: CompletionRequest
    ) -> CompletionResult:
        """Run one completion. Raises ZAICLIError with a classified code."""
        import time

        if self.status() is not ProviderStatus.OPERATIONAL or not self._cli_path:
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

        command: list[str] = [self._cli_path]
        capabilities = set(model.capabilities)
        if "vision" in capabilities:
            command.append("vision")
        else:
            command.append("chat")
        command += ["--prompt", prompt]
        if system_parts:
            command += ["--system", "\n".join(system_parts)]

        timeout = request.timeout_seconds or self._settings.ai_default_timeout_seconds
        out_file = (
            Path(self._settings.ai_work_dir)
            / f"zai-{os.getpid()}-{uuid.uuid4().hex}.json"
        )
        out_file.parent.mkdir(parents=True, exist_ok=True)
        command += ["--output", str(out_file)]

        env = {k: os.environ[k] for k in _ENV_ALLOWLIST if k in os.environ}

        t0 = time.monotonic()
        process: subprocess.Popen[str] | None = None
        try:
            # Own session -> we can kill the whole process group (the CLI
            # may spawn children); stdin closed - it must not wait on tty.
            process = subprocess.Popen(  # noqa: S603 - fixed binary, fixed args
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                env=env,
                start_new_session=True,
            )
            try:
                _stdout, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._kill_group(process)
                _stdout, stderr = process.communicate()
                raise ZAICLIError(
                    AIErrorCode.AI_TIMEOUT,
                    f"z-ai CLI timed out after {timeout:g}s (process group killed)",
                ) from None
            latency_ms = int((time.monotonic() - t0) * 1000)
            self.last_latency_ms = latency_ms

            if process.returncode != 0 or not out_file.exists():
                tail = (stderr or _stdout or "").strip()[-400:]
                code = self._classify_stderr(tail)
                raise ZAICLIError(code, f"z-ai CLI failed: {tail or 'no output'}")

            try:
                payload = self._read_capped(out_file)
            except _InvalidOutputError as exc:
                raise ZAICLIError(
                    AIErrorCode.AI_INVALID_RESPONSE,
                    f"z-ai CLI output invalid: {exc}",
                ) from exc
            result = self._parse_response(payload, model, latency_ms)
            import time as _time

            self.last_success_at = _time.time()
            return result
        finally:
            # Every path cleans the temp file; latency is always recorded.
            self.last_latency_ms = int((time.monotonic() - t0) * 1000)
            out_file.unlink(missing_ok=True)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    @staticmethod
    def _kill_group(process: subprocess.Popen[str]) -> None:
        """Force-kill the subprocess's whole session; reap it after."""
        try:
            group = os.getpgid(process.pid)
            os.killpg(group, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            # Already dead or not ours: fall back to a direct kill.
            with contextlib.suppress(OSError):
                process.kill()

    @staticmethod
    def _read_capped(path: Path) -> dict:
        """Read the CLI's JSON output with a hard size cap and shape check."""
        with path.open("rb") as fh:
            data = fh.read(_OUTPUT_CAP_BYTES + 1)
        if len(data) > _OUTPUT_CAP_BYTES:
            raise _InvalidOutputError(f"output exceeds {_OUTPUT_CAP_BYTES} bytes cap")
        try:
            payload = json.loads(data)
        except json.JSONDecodeError as exc:
            raise _InvalidOutputError(f"invalid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise _InvalidOutputError(
                f"expected a JSON object, got {type(payload).__name__}"
            )
        return payload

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
            return AIErrorCode.AI_TIMEOUT
        if "auth" in lowered or "401" in lowered or "403" in lowered:
            return ErrorCode.UNAUTHENTICATED
        if "network" in lowered or "connect" in lowered:
            return ErrorCode.PROVIDER_FAILURE
        return ErrorCode.PROVIDER_FAILURE

    def _parse_response(
        self, payload: dict, model: ModelDescriptor, latency_ms: int
    ) -> CompletionResult:
        def _invalid(reason: str) -> ZAICLIError:
            return ZAICLIError(AIErrorCode.AI_INVALID_RESPONSE, reason)

        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise _invalid("z-ai CLI response had no choices")
        first = choices[0]
        if not isinstance(first, dict):
            raise _invalid("z-ai CLI choice is not an object")
        message = first.get("message")
        if not isinstance(message, dict):
            raise _invalid("z-ai CLI choice has no message object")
        text = message.get("content")
        if not isinstance(text, str) or not text.strip():
            raise _invalid("z-ai CLI response had empty content")
        usage_raw = payload.get("usage")
        if not isinstance(usage_raw, dict):
            usage_raw = {}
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
            finish_reason=first.get("finish_reason"),
        )


class _InvalidOutputError(Exception):
    """Internal: CLI output unreadable/oversized/malformed."""
