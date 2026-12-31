"""Provider-neutral broker adapter contract.

A broker adapter is the ONLY sanctioned route from demo orders to an external
demo broker. Submission responses are not execution proof: adapters expose
order status/fills so the platform can reconcile broker-confirmed state.

No production adapter ships with this milestone: ``BROKER_ADAPTERS`` is empty
and the demo trading tools honestly report ``unconfigured`` until a verified
adapter with permitted credentials exists. Tests inject a fake driver into
the registry to prove the contract; that never leaves the test suite.

Real-money routing is architecturally absent from this seam: adapters are
for DEMO accounts only (the ``demo:trade`` tier; the platform's real-trading
boundary stays runtime-gated off).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar

from ..config import Settings
from ..errors import AppError, ErrorCode

if TYPE_CHECKING:
    from .paper import PaperBroker

#: The internal paper venue's settings name (see paper.py).
PAPER_BROKER_NAME = "paper-simulated"


class BrokerOrderState(StrEnum):
    """Neutral order states across brokers (superset)."""

    REQUESTED = "requested"        # locally created, not yet sent
    SUBMITTED = "submitted"        # broker acknowledged receipt
    ACCEPTED = "accepted"          # broker accepted into the book
    REJECTED = "rejected"          # broker refused the order
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    UNKNOWN = "unknown"           # broker could not report status


#: Terminal states (no further transitions).
TERMINAL_STATES = frozenset(
    {
        BrokerOrderState.FILLED,
        BrokerOrderState.REJECTED,
        BrokerOrderState.CANCELLED,
        BrokerOrderState.EXPIRED,
    }
)


@dataclass
class BrokerOrderRequest:
    """Order as handed to a broker adapter."""

    order_id: str
    idempotency_key: str | None
    instrument: str
    side: str            # "buy" | "sell"
    order_type: str      # "market" | "limit"
    quantity: float
    limit_price: float | None
    created_at: datetime
    #: Optional InstrumentSpec JSON (Zhimski's contract): when present, the
    #: venue validates the volume grid / P&L conversion against it.
    instrument_spec: dict[str, Any] | None = None


@dataclass
class BrokerSubmission:
    """Immediate broker response to a submission — NOT execution proof."""

    broker_order_id: str | None
    state: BrokerOrderState
    message: str = ""


@dataclass
class BrokerOrderStatus:
    """Broker-confirmed status after reconciliation."""

    broker_order_id: str
    state: BrokerOrderState
    filled_quantity: float = 0.0
    average_fill_price: float | None = None
    costs: dict[str, float] = field(default_factory=dict)
    updated_at: datetime | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class BrokerAdapter(ABC):
    """Contract for real demo-broker drivers (none shipped yet)."""

    name: ClassVar[str]
    requires_credentials: ClassVar[bool] = True
    supports_limit_orders: ClassVar[bool] = True
    supports_order_cancel: ClassVar[bool] = True
    broker_docs: ClassVar[str] = ""

    @abstractmethod
    def account_metadata(self, credentials: dict[str, str]) -> dict[str, Any]:
        """Demo account identity/leverage/currency from the real broker."""

    @abstractmethod
    def submit_order(
        self, request: BrokerOrderRequest, credentials: dict[str, str]
    ) -> BrokerSubmission:
        """Route a demo order to the broker. Raises on transport failure."""

    @abstractmethod
    def order_status(
        self, broker_order_id: str, credentials: dict[str, str]
    ) -> BrokerOrderStatus:
        """Broker-confirmed status and fills (reconciliation source)."""

    @abstractmethod
    def cancel_order(
        self, broker_order_id: str, credentials: dict[str, str]
    ) -> bool:
        """Request cancellation; truth is read back via order_status."""

    @abstractmethod
    def market_available(self, instrument: str) -> bool:
        """Whether the instrument is currently tradeable at the broker."""


#: Registry of real adapter drivers. EMPTY by design (honesty): no verified
#: demo-broker driver exists in this milestone. Test doubles register here.
BROKER_ADAPTERS: dict[str, type[BrokerAdapter]] = {}


class DemoBrokerError(AppError):
    """Honest broker-seam failure (submission/cancel/status transport)."""

    def __init__(self, message: str, *, details: object | None = None) -> None:
        super().__init__(
            message, code=ErrorCode.PROVIDER_FAILURE, http_status=503, details=details
        )


@dataclass
class BrokerResolution:
    """Resolved broker seam state (like market-data status resolution)."""

    configured: bool
    driver: BrokerAdapter | PaperBroker | None
    credentials: dict[str, str]
    status: str          # tool status string
    detail: str
    #: True when the driver is Eurelia's INTERNAL paper simulator (SIMULATED
    #: execution - never an external broker; fills labelled paper_simulated).
    is_paper: bool = False


def resolve_broker(settings: Settings) -> BrokerResolution:
    """Resolve the demo-broker seam from settings; never fabricates a driver.

    Resolution order: the internal paper venue (name ``paper-simulated``)
    is first-party and deterministic; every OTHER name must come from the
    external ``BROKER_ADAPTERS`` registry - which ships EMPTY, so any other
    configured name stays honestly ``unavailable``.
    """
    name = settings.demo_broker.strip().lower()
    if not name:
        return BrokerResolution(
            configured=False, driver=None, credentials={},
            status="unconfigured",
            detail="no demo broker adapter configured (MONEYPULATOR_DEMO_BROKER)",
        )
    if name == PAPER_BROKER_NAME:
        from .paper import PaperBroker, PaperFillAssumptions

        assumptions = PaperFillAssumptions(
            spread=settings.paper_spread,
            slippage=settings.paper_slippage,
            commission_per_unit=settings.paper_commission_per_unit,
        )
        return BrokerResolution(
            configured=True,
            driver=PaperBroker(assumptions),
            credentials={},
            status="operational",
            detail=(
                "internal PAPER venue (SIMULATED execution; deterministic "
                "first-party simulator - NOT an external broker; fills are "
                "paper_simulated_fill)"
            ),
            is_paper=True,
        )
    adapter_cls = BROKER_ADAPTERS.get(name)
    if adapter_cls is None:
        return BrokerResolution(
            configured=False, driver=None, credentials={},
            status="unavailable",
            detail=f"broker {name!r} configured but no driver is implemented",
        )
    credentials = {
        "api_key": settings.demo_broker_api_key,
        "api_secret": settings.demo_broker_api_secret,
    }
    if adapter_cls.requires_credentials and not credentials["api_key"]:
        return BrokerResolution(
            configured=False, driver=None, credentials=credentials,
            status="unconfigured",
            detail=f"broker {name!r} requires credentials "
            "(MONEYPULATOR_DEMO_BROKER_API_KEY)",
        )
    return BrokerResolution(
        configured=True,
        driver=adapter_cls(),
        credentials=credentials,
        status="operational",
        detail=f"broker {name!r} driver active (demo accounts only)",
    )
