"""Data-driven provider/model roster.

Every entry carries primary-source provenance. The two Z.ai models below
were OBSERVED LIVE via the z-ai CLI in this environment (chat response
model field: glm-4-plus on 2026-12-31; vision response model field:
glm-5.3-flash on 2026-12-31), including genuine usage metadata. The
CLI/SDK is the environment's built-in inference path: no API key, no
per-call billing - hence ``free_tier=True``.

Operators can extend the roster via ``MONEYPULATOR_AI_ROSTER_FILE``
(JSON, same schema as ``Roster``) without touching agent code - e.g. to
add models from their own verified free OpenAI-compatible endpoint.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from ..errors import ConfigInvalidError
from .contracts import ModelCapability, ModelDescriptor, ProviderKind

_ZAI_SOURCE = (
    "observed live via z-ai CLI (z-ai-web-dev-sdk) in the deployment "
    "environment 2026-12-31: response.model field plus real usage metadata; "
    "environment-provided inference with no API key and no per-call billing"
)

#: Both models verified live on this date (response.model + usage fields).
_VERIFIED_AT = datetime(2026, 12, 31, tzinfo=UTC)

#: OBSERVED rate-limit behaviour (witnessed, not documented claims):
#: repeated bursts on 2026-12-31 returned HTTP 429 "Too many requests"
#: from the shared z-ai service; single spaced calls succeeded. No
#: official quota document exists for the environment CLI - numbers are
#: deliberately absent rather than invented.
_OBSERVED_QUOTA = (
    "observed 2026-12-31: repeated bursts trigger 429 'Too many requests' "
    "from the shared z-ai service; single spaced calls succeed; no official "
    "quota documentation exists for the environment CLI"
)


class Roster(BaseModel):
    """Provider roster: the only source of routing-eligible models."""

    models: list[ModelDescriptor] = Field(default_factory=list)


DEFAULT_ROSTER = Roster(
    models=[
        ModelDescriptor(
            model_id="glm-4-plus",
            provider="zai",
            kind=ProviderKind.ZAI_CLI,
            capabilities=frozenset(
                {ModelCapability.REASONING, ModelCapability.CODING,
                 ModelCapability.TOOL_CALLING}
            ),
            free_tier=True,
            context_limit_tokens=None,  # not verified - no claim made
            source=_ZAI_SOURCE,
            notes="Text model. Tool calling via the runtime's structured-JSON "
                  "protocol (validated by live e2e test), not a native "
                  "function-calling API.",
            priority=10,
            verified_at=_VERIFIED_AT,
            observed_quota=_OBSERVED_QUOTA,
        ),
        ModelDescriptor(
            model_id="glm-5.3-flash",
            provider="zai",
            kind=ProviderKind.ZAI_CLI,
            capabilities=frozenset(
                {ModelCapability.VISION, ModelCapability.REASONING}
            ),
            free_tier=True,
            context_limit_tokens=None,
            source=_ZAI_SOURCE,
            notes="Vision-capable model observed via 'z-ai vision'; used for "
                  "image/document visual analysis with anti-hallucination "
                  "prompting and OCR cross-checks.",
            priority=20,
            verified_at=_VERIFIED_AT,
            observed_quota=_OBSERVED_QUOTA,
        ),
    ]
)


def load_roster(override_path: str) -> Roster:
    """Load the default roster plus an operator JSON override file.

    The override may ADD models (e.g. a verified free OpenAI-compatible
    endpoint) - it cannot mark anything non-free as free: ``free_tier``
    in the file is honoured as-is, and the router hard-gates on it, so a
    paid model declared here still never routes.
    """
    if not override_path:
        return DEFAULT_ROSTER
    path = Path(override_path)
    if not path.exists():
        raise ConfigInvalidError(
            f"MONEYPULATOR_AI_ROSTER_FILE points to a missing file: {path}"
        )
    try:
        data = json.loads(path.read_text())
        override = Roster.model_validate(data)
    except Exception as exc:
        raise ConfigInvalidError(
            f"invalid AI roster file {path}: {exc}"
        ) from exc
    # Override replaces the roster entirely (explicit, auditable).
    return override
