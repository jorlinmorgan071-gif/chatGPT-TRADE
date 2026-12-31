"""Roles, permissions and the real-trading boundary.

Permission model:
- Roles have a default permission set.
- API keys may narrow (never widen) permissions via explicit scopes.
- ``real:trade`` is additionally gated at runtime by
  ``Settings.real_trading_enabled`` - even an admin cannot trade real money
  unless the platform was explicitly configured for it.
"""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    USER = "user"
    SERVICE = "service"


class Permission(StrEnum):
    # Memory & conversations
    MEMORY_READ = "memory:read"
    MEMORY_WRITE = "memory:write"
    CONVERSATIONS_READ = "conversations:read"
    CONVERSATIONS_WRITE = "conversations:write"

    # Platform services
    TOOLS_READ = "tools:read"
    TOOLS_INVOKE = "tools:invoke"
    AGENTS_READ = "agents:read"
    AGENTS_WRITE = "agents:write"
    ORCHESTRATOR_RUN = "orchestrator:run"
    EVENTS_READ = "events:read"
    NOTIFICATIONS_READ = "notifications:read"
    NOTIFICATIONS_WRITE = "notifications:write"

    # Administration
    ADMIN_USERS = "admin:users"
    ADMIN_AUDIT = "admin:audit"

    # File intake (Mission 04 visual/document tools)
    FILES_READ = "files:read"
    FILES_WRITE = "files:write"

    # Trading boundaries (deliberately separate tiers)
    MARKET_READ = "market:read"      # read-only market data
    DEMO_TRADE = "demo:trade"        # simulated/paper trading only
    REAL_TRADE = "real:trade"        # real-money trading; runtime-gated, off by default


_USER_PERMISSIONS = frozenset(
    {
        Permission.MEMORY_READ,
        Permission.MEMORY_WRITE,
        Permission.CONVERSATIONS_READ,
        Permission.CONVERSATIONS_WRITE,
        Permission.TOOLS_READ,
        Permission.TOOLS_INVOKE,
        Permission.AGENTS_READ,
        Permission.ORCHESTRATOR_RUN,
        Permission.NOTIFICATIONS_READ,
        Permission.NOTIFICATIONS_WRITE,
        Permission.MARKET_READ,
        Permission.DEMO_TRADE,
        Permission.FILES_READ,
        Permission.FILES_WRITE,
    }
)

_ADMIN_PERMISSIONS = _USER_PERMISSIONS | frozenset(
    {
        Permission.AGENTS_WRITE,
        Permission.EVENTS_READ,
        Permission.ADMIN_USERS,
        Permission.ADMIN_AUDIT,
        Permission.REAL_TRADE,
    }
)
# files:read/write included in the user set above; admins inherit it.

# Service keys start with nothing and must be granted scopes explicitly.
_SERVICE_PERMISSIONS: frozenset[Permission] = frozenset()

ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    Role.ADMIN: _ADMIN_PERMISSIONS,
    Role.USER: _USER_PERMISSIONS,
    Role.SERVICE: _SERVICE_PERMISSIONS,
}


def resolve_permissions(
    role: str, scopes: list[str] | None
) -> frozenset[str]:
    """Effective permission set for a role, optionally narrowed by scopes.

    Scopes may only restrict: any scope outside the role's default set is
    ignored (fail-closed), except for service keys which may be granted
    whitelisted scopes explicitly.
    """
    base = ROLE_PERMISSIONS.get(role, frozenset())
    if scopes is None:
        return frozenset(p.value for p in base)
    allowed = {p.value for p in base} if role != Role.SERVICE else {p.value for p in Permission}
    return frozenset(s for s in scopes if s in allowed)


def has_permissions(granted: frozenset[str], required: frozenset[str]) -> bool:
    """True when every required permission is granted."""
    return required.issubset(granted)
