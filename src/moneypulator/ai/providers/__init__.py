"""AI provider adapters."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...config import Settings
from ..contracts import ProviderKind
from .openai_compat import OpenAICompatProvider
from .zai_cli import ZAICLIProvider

if TYPE_CHECKING:
    from ..router import ProviderAdapter


def build_providers(settings: Settings) -> dict[str, ProviderAdapter]:
    """One adapter instance per provider kind present in the roster."""
    providers: dict[str, ProviderAdapter] = {
        ProviderKind.ZAI_CLI: ZAICLIProvider(settings),
        ProviderKind.OPENAI_COMPAT: OpenAICompatProvider(settings),
    }
    return providers
