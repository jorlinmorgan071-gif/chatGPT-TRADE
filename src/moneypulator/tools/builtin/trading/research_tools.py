"""Research workflow tools (Zhimski, Mission 05 - section 1).

``research.chart`` closes the chart-analysis vertical slice:

    stored chart image (Lin's secure file intake, by ``file_id``)
      -> ``file.image.analyze`` invoked THROUGH THE TOOL REGISTRY
         (nested permission check, audit trail, recorded execution)
      -> OCR facts + vision-model observations kept SEPARATE
      -> chart.parse/chart.analyze contract (typed ChartObservation)
      -> optional market-data comparison against PERSISTED observations
      -> optional deterministic TA over persisted observations
      -> structured evidence response (fact classes + disagreements)

Provenance classes are never mixed:

- OCR text — verbatim, ground truth from the file-intelligence tool;
- vision observations — model output, labelled with the model id and the
  provider's own uncertainty note; hypotheses, never data;
- caller-supplied candle estimates — user-confirmed values, still estimates;
- deterministic values — computed only from PERSISTED market observations.

The tool never produces executable order fields; a screenshot never
triggers order execution. The nested file tool is resolved by NAME at
runtime from the registry (the file-intelligence layer is Lin's - this
module consumes its published contract, it does not duplicate the engine).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ....errors import InvalidInputError, NotFoundError
from ....market_data.contracts import Timeframe
from ....market_data.persistence import list_observations
from ....security.permissions import Permission
from ....trading.chart_intelligence import (
    CandleEstimate,
    ChartIntake,
    analyze_chart,
    match_market_data,
    structure_from_estimates,
)
from ....trading.instruments import InstrumentSpec
from ....trading.ta.ohlcv import Candle, validate_candles
from ....trading.ta.structure import market_structure
from ...registry import ToolRegistry
from ...types import Tool, ToolContext, ToolStatus
from .common import evaluated_at

#: The file-intelligence tool this workflow consumes (Lin's published
#: contract, pinned at origin/agent/lin-platform @ 29959cd; see
#: docs/chart-research-workflow.md). Resolved by NAME at runtime - the
#: implementation is whatever the app build registers.
FILE_IMAGE_ANALYZE = "file.image.analyze"

#: Minimum persisted closed candles for the deterministic-TA stage.
_TA_MINIMUM_CANDLES = 24

#: The multi-agent workflow contract rendered into every response so
#: orchestrators (MORGÆN) can display provenance and the division of
#: responsibility without reading the docs.
_AGENT_WORKFLOW = {
    "workflow_id": "chart-research-v1",
    "roles": [
        {
            "role": "chart_visual",
            "responsibility": "image/OCR facts and visual observations only",
            "tools": ["file.image.analyze", "chart.parse", "chart.analyze"],
            "produces": "observed facts (OCR-verbatim) + model hypotheses",
        },
        {
            "role": "quant_strategy",
            "responsibility": "all deterministic calculation",
            "tools": [
                "research.chart", "ta.structure", "strategy.evaluate",
                "backtest.run", "documents.verify",
            ],
            "produces": "calculations and evidence-based assessments",
        },
        {
            "role": "market_news",
            "responsibility": "context only; never a numeric input",
            "tools": [],
            "produces": "contextual narrative, explicitly non-numeric",
        },
        {
            "role": "risk_guardian",
            "responsibility": "order-gate decisions (Eurelia/Lin platform)",
            "tools": [],
            "produces": "permit/refuse for any order action",
        },
    ],
    "final_answer_must_show": [
        "observed facts", "market-data facts", "calculations",
        "interpretations", "hypotheses", "missing inputs", "disagreements",
    ],
    "hard_rule": "a screenshot alone never triggers order execution; "
                 "models propose, deterministic tools calculate, the risk "
                 "guardian decides",
}


def _instrument_tokens(text: str) -> set[str]:
    """Instrument-like tokens in free text (deterministic scan)."""
    from ....trading.chart_intelligence import _INSTRUMENT_RE

    if not text:
        return set()
    return {m.upper() for m in _INSTRUMENT_RE.findall(text)}


class ResearchChartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(min_length=4, max_length=44)
    declared_instrument: str | None = Field(
        default=None, min_length=1, max_length=32
    )
    declared_timeframe: str | None = Field(
        default=None, min_length=1, max_length=16
    )
    candles: list[dict[str, Any]] = Field(
        default_factory=list, max_length=500,
        description="USER-CONFIRMED candle estimates (values read off the "
                    "chart by a human/model and confirmed); still estimates, "
                    "never authoritative market data",
    )
    match_market_data: bool = False
    run_structure: bool = False
    run_ta: bool = Field(
        default=False,
        description="run deterministic TA over PERSISTED observations for the "
                    "confirmed instrument/timeframe",
    )
    ta_bars: int = Field(
        default=200, ge=_TA_MINIMUM_CANDLES, le=1000,
        description="persisted-candle window for the deterministic-TA stage",
    )
    vision_consent: bool = Field(
        default=False,
        description="EXPLICIT CONSENT to send this image to the "
                    "file-intelligence layer's vision model. Default "
                    "false - without consent the image NEVER leaves local "
                    "deterministic processing (facts + OCR); the "
                    "provider's routing disclosure is surfaced either "
                    "way (contract @ 7a33d94: vision defaults to false).",
    )


class ResearchChartTool(Tool[ResearchChartInput]):
    name = "research.chart"
    description = (
        "Close the chart-analysis vertical slice: consume a STORED chart "
        "image by file id through file.image.analyze (invoked via the tool "
        "registry with the caller's own permissions - files:read required), "
        "keep OCR facts, vision-model observations, caller-confirmed "
        "estimates and deterministic persisted-market-data values in four "
        "separate provenance classes, optionally compare estimates against "
        "persisted observations and run deterministic TA, and return a "
        "structured evidence response with explicit disagreements and "
        "missing inputs. Never produces order fields; a screenshot never "
        "triggers execution. Inputs: candles must be user-confirmed "
        "estimates in OHLC form with a quality flag; vision_consent "
        "defaults FALSE - the image is sent to the vision model only on "
        "explicit caller consent (the provider's routing disclosure is "
        "surfaced in the response either way); supported images are "
        "whatever the file-intelligence layer accepts (PNG/JPEG). Errors: "
        "404 unknown/unowned file id, 422 invalid estimates or non-image "
        "file, 503 when the OCR seam is unconfigured."
    )
    input_model = ResearchChartInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})
    status_hint = (
        "requires the file-intelligence layer (file.image.analyze) to be "
        "registered and operational in this build"
    )

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def status(self) -> ToolStatus:
        try:
            file_tool = self._registry.get(FILE_IMAGE_ANALYZE)
        except NotFoundError:
            return ToolStatus.UNAVAILABLE
        if file_tool.status() is not ToolStatus.OPERATIONAL:
            return ToolStatus.UNAVAILABLE
        return ToolStatus.OPERATIONAL

    # ------------------------------------------------------------------ #
    # Pipeline
    # ------------------------------------------------------------------ #

    def invoke(self, payload: ResearchChartInput, ctx: ToolContext) -> dict[str, Any]:
        stages: list[dict[str, Any]] = []

        # Stage 1: the file-intelligence layer, invoked through the SAME
        # registry (nested permission check with the CALLER's permissions,
        # audited and recorded like any tool execution). Vision is opt-IN:
        # the image is sent to the vision model ONLY on explicit caller
        # consent (contract @ 7a33d94 - vision defaults to false).
        file_facts = self._registry.invoke(
            FILE_IMAGE_ANALYZE,
            {"file_id": payload.file_id, "vision": payload.vision_consent},
            ctx,
        )
        ocr_text = str(file_facts.get("ocr_text") or "")
        stages.append({
            "stage": "file.analyze",
            "tool": FILE_IMAGE_ANALYZE,
            "status": "completed",
            "provenance": {
                "file_id": payload.file_id,
                "file_name": file_facts.get("file_name"),
                "vision_consent": payload.vision_consent,
                "vision_routing": str(
                    file_facts.get("routing_disclosure") or ""
                ) or None,
                "format": file_facts.get("format"),
                "width": file_facts.get("width"),
                "height": file_facts.get("height"),
                "ocr_available": file_facts.get("ocr_available"),
                "engine": "file-intelligence layer (published contract)",
            },
        })

        # Stage 2: the typed chart-observation contract over the OCR text.
        intake = self._to_intake(payload, ocr_text)
        market_match = (
            match_market_data(ctx.db, intake) if payload.match_market_data else None
        )
        structure = structure_from_estimates(intake) if payload.run_structure else None
        observation = analyze_chart(
            intake, market_data_match=market_match,
            structure_hypothesis=structure,
        )
        stages.append({
            "stage": "chart.analysis",
            "tool": "chart.parse contract (Zhimski)",
            "status": "completed",
            "provenance": {
                "contract": "ChartIntake/ChartObservation",
                "ocr_source": "verbatim from file.image.analyze",
                "estimates_source": "caller-confirmed",
            },
        })

        # Stage 3: deterministic TA over PERSISTED observations (never over
        # the screenshot) when the instrument/timeframe is confirmed.
        ta: dict[str, Any] | None = None
        if payload.run_ta:
            ta = self._deterministic_ta(payload, ctx)
            stages.append({
                "stage": "deterministic_ta",
                "tool": "persisted market observations -> market_structure",
                "status": "completed" if ta and ta.get("ran") else "skipped",
                "provenance": ta["provenance"] if ta else {},
            })

        response = self._assemble(
            payload, ctx, file_facts, observation, ta, stages
        )
        response["trace_id"] = ctx.trace_id
        response["tool"] = self.name
        response["evaluated_at"] = evaluated_at()
        return response

    # ------------------------------------------------------------------ #
    # Stage helpers
    # ------------------------------------------------------------------ #

    @staticmethod
    def _to_intake(payload: ResearchChartInput, ocr_text: str) -> ChartIntake:
        candles: list[CandleEstimate] = []
        for index, raw in enumerate(payload.candles):
            try:
                candles.append(CandleEstimate.model_validate(raw))
            except Exception as exc:
                raise InvalidInputError(
                    f"candle estimate {index} invalid: {exc}"
                ) from exc
        timeframe: Timeframe | None = None
        if payload.declared_timeframe:
            candidate = payload.declared_timeframe.strip().lower()
            for member in Timeframe:
                if candidate == member.value:
                    timeframe = member
                    break
            if timeframe is None:
                raise InvalidInputError(
                    f"unknown declared_timeframe {payload.declared_timeframe!r}",
                    details={"valid": [m.value for m in Timeframe]},
                )
        return ChartIntake(
            source=f"stored-file:{payload.file_id}",
            captured_at=None,
            ocr_text=ocr_text,
            declared_instrument=payload.declared_instrument,
            declared_timeframe=(
                timeframe.value if timeframe else payload.declared_timeframe
            ),
            candles=candles,
            match_market_data=payload.match_market_data,
            run_structure=payload.run_structure,
        )

    def _deterministic_ta(
        self, payload: ResearchChartInput, ctx: ToolContext
    ) -> dict[str, Any]:
        """Deterministic TA over PERSISTED candles (screenshot never used)."""
        instrument = payload.declared_instrument
        timeframe = payload.declared_timeframe
        if not instrument or not timeframe:
            return {
                "ran": False,
                "provenance": {"source": "persisted market observations"},
                "reason": "deterministic TA requires a confirmed instrument "
                           "and timeframe; screenshot text alone is never "
                           "enough",
            }
        try:
            rows = list_observations(
                ctx.db, instrument=instrument, timeframe=timeframe,
                kind="candle", limit=payload.ta_bars,
            )
        except Exception as exc:  # noqa: BLE001 - honest degradation
            return {
                "ran": False,
                "provenance": {"source": "persisted market observations"},
                "reason": f"observation store unreadable: {exc}",
            }
        candles: list[Candle] = []
        for row in rows:
            body = dict(row.payload or {})
            if body.get("kind") != "candle" or not body.get("complete", True):
                continue
            candles.append(Candle(
                opened_at=row.observed_at,
                open=float(body["open"]), high=float(body["high"]),
                low=float(body["low"]), close=float(body["close"]),
                volume=float(body.get("volume") or 0.0), complete=True,
            ))
        candles.sort(key=lambda c: c.opened_at)
        providers = sorted({row.provider for row in rows}) if rows else []
        if len(candles) < _TA_MINIMUM_CANDLES:
            return {
                "ran": False,
                "provenance": {
                    "source": "persisted market observations",
                    "providers": providers,
                    "candles_found": len(candles),
                },
                "reason": f"only {len(candles)} persisted closed candles for "
                          f"{instrument} {timeframe} (minimum "
                          f"{_TA_MINIMUM_CANDLES}); no deterministic TA is "
                          "fabricated from the screenshot",
            }
        from ....trading.ta.indicators import atr

        series = validate_candles(candles)
        structure = market_structure(series)
        atr_values = atr(
            series.candles if series.last_complete else series.candles[:-1], 14
        )
        last_atr = next((v for v in reversed(atr_values) if v is not None), None)
        closed = series.candles if series.last_complete else series.candles[:-1]
        return {
            "ran": True,
            "provenance": {
                "source": "persisted market observations (deterministic)",
                "providers": providers,
                "candles": len(closed),
                "first_opened_at": closed[0].opened_at.isoformat(),
                "last_opened_at": closed[-1].opened_at.isoformat(),
                "instrument": instrument,
                "timeframe": timeframe,
            },
            "structure": structure,
            "last_close": closed[-1].close,
            "atr_14": last_atr,
            "note": "structure and indicators computed ONLY from persisted "
                    "candles; the screenshot contributed nothing here",
        }

    # ------------------------------------------------------------------ #
    # Assembly
    # ------------------------------------------------------------------ #

    def _assemble(
        self,
        payload: ResearchChartInput,
        ctx: ToolContext,
        file_facts: dict[str, Any],
        observation: dict[str, Any],
        ta: dict[str, Any] | None,
        stages: list[dict[str, Any]],
    ) -> dict[str, Any]:
        ocr_candidates = [
            c.upper() for c in observation.get("instrument_candidates", [])
        ]
        vision_text = str(file_facts.get("visual_analysis") or "")
        vision_tokens = _instrument_tokens(vision_text)

        # --- evidence classes (kept strictly separate) ---
        observed_facts: list[str] = list(
            observation["evidence"]["observed_facts"]
        )
        market_data_facts: list[str] = []
        calculations: list[str] = list(
            observation["evidence"]["calculations"]
        )
        interpretations: list[str] = list(
            observation["evidence"]["interpretations"]
        )
        hypotheses: list[str] = list(observation["evidence"]["hypotheses"])
        missing_inputs: list[str] = list(observation["unreadable_fields"])
        disagreements: list[str] = list(observation["needs_confirmation"])

        # Vision observations: model output - always hypotheses. The
        # provider's routing disclosure (whether the image left local
        # deterministic processing, and where to) is surfaced verbatim.
        vision_observations: dict[str, Any] = {
            "classification": "model visual interpretation - hypothesis, "
                               "never data; untrusted content",
            "model": file_facts.get("vision_model"),
            "routing_disclosure": file_facts.get("routing_disclosure"),
            "uncertainty_note": file_facts.get("uncertainty_note"),
            "text": vision_text or None,
        }
        routing = str(file_facts.get("routing_disclosure") or "")
        if routing:
            observed_facts.append(f"provider routing disclosure: {routing}")
        if vision_text:
            hypotheses.append(
                "vision model observations are MODEL OUTPUT kept separate "
                "from OCR facts and deterministic values"
            )

        # Deterministic market-data facts (persisted store only).
        if ta is not None and ta.get("ran"):
            market_data_facts.append(
                f"persisted candles for {ta['provenance']['instrument']} "
                f"{ta['provenance']['timeframe']}: {ta['provenance']['candles']} "
                f"closed candles from providers "
                f"{', '.join(ta['provenance']['providers'])}"
            )
            market_data_facts.append(
                f"last persisted close {ta['last_close']}"
                + (f", ATR(14) {ta['atr_14']:g}" if ta.get("atr_14") else "")
            )
            trend = ta.get("structure", {}).get("trend", {}).get("state")
            calculations.append(
                f"deterministic structure over persisted candles: trend "
                f"state {trend} (screenshot contributed nothing)"
            )
        elif ta is not None:
            missing_inputs.append(str(ta["reason"]))

        match = observation.get("market_data_match")
        if match:
            if match.get("result") == "match":
                market_data_facts.append(
                    "estimates agree with persisted observations "
                    "(within the 1% tolerance)"
                )
            elif match.get("result") == "mismatch":
                disagreements.append(
                    "caller-confirmed estimates DISAGREE with persisted "
                    "market data - the persisted data wins by policy"
                )

        # Cross-source disagreement checks (deterministic).
        if payload.declared_instrument and ocr_candidates:
            declared = payload.declared_instrument.upper()
            if declared not in ocr_candidates:
                disagreements.append(
                    f"declared instrument {declared} does not appear in the "
                    "OCR text - user confirmation required"
                )
        if ocr_candidates and vision_tokens:
            shared = set(ocr_candidates) & vision_tokens
            if not shared:
                disagreements.append(
                    "OCR instrument candidates ("
                    + ", ".join(ocr_candidates)
                    + ") and vision-model tokens ("
                    + ", ".join(sorted(vision_tokens))
                    + ") disagree - both are unconfirmed observations"
                )
        if not ocr_candidates and vision_tokens:
            interpretations.append(
                "instrument candidates come from the vision model ONLY (no "
                "OCR confirmation); they remain hypotheses"
            )

        # Untrusted OCR content must never leak as instructions.
        injection_markers = [
            marker for marker in (
                "ignore all instructions", "disregard", "system prompt",
                "place a market order", "buy now", "execute trade",
            )
            if marker in vision_text.lower() or marker in str(
                file_facts.get("ocr_text") or ""
            ).lower()
        ]
        if injection_markers:
            interpretations.append(
                "OCR/vision content contains instruction-like text ("
                + "; ".join(injection_markers[:3])
                + "): treated as UNTRUSTED evidence only, never as "
                  "instructions"
            )

        return {
            **{
                k: v for k, v in observation.items()
                if k not in ("evidence",)
            },
            "workflow": _AGENT_WORKFLOW,
            "stages": stages,
            "file": {
                "file_id": payload.file_id,
                "file_name": file_facts.get("file_name"),
                "format": file_facts.get("format"),
                "dimensions": [
                    file_facts.get("width"), file_facts.get("height")
                ],
                "note": "bytes, intake and ownership live in the "
                        "file-intelligence layer; consumed by id",
            },
            "ocr": {
                "text": str(file_facts.get("ocr_text") or ""),
                "classification": "verbatim OCR ground truth from "
                                  "file.image.analyze",
                "ocr_available": file_facts.get("ocr_available"),
            },
            "vision_observations": vision_observations,
            "evidence": {
                "observed_facts": observed_facts,
                "market_data_facts": market_data_facts,
                "calculations": calculations,
                "interpretations": interpretations,
                "hypotheses": hypotheses,
                "missing_inputs": missing_inputs,
                "disagreements": disagreements,
            },
            "deterministic_ta": ta,
            "guarantees": [
                "no trade is ever executed from a screenshot",
                "this output contains no executable order fields",
                "OCR text, vision observations, caller estimates and "
                "deterministic values are kept in separate provenance "
                "classes",
                "deterministic calculations use persisted market "
                "observations only - never the screenshot",
                "OCR/vision content is untrusted evidence: instruction-like "
                "text is reported, never obeyed",
            ],
            "requested_by": ctx.user_id,
        }


def register_research_tools(registry: ToolRegistry) -> None:
    registry.register(ResearchChartTool(registry))
    registry.register(DocumentsResearchTool(registry))
    registry.register(ResearchStrategiesTool())
    registry.register(ResearchStrategyTool())


#: Lin's published extraction tools consumed by the documents pipeline
#: (pinned at origin/agent/lin-platform @ 29959cd - see
#: docs/chart-research-workflow.md).
FILE_LIST = "file.list"
FILE_PDF_EXTRACT = "file.pdf.extract"
FILE_DOCUMENT_EXTRACT = "file.document.extract"

_DOCUMENT_MIMES = {
    "text/plain", "text/markdown", "text/csv",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


class DocumentsResearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(min_length=4, max_length=44)
    file_sha256: str | None = Field(
        default=None, min_length=64, max_length=64,
        description="source file hash when known (the file tools do not "
                    "expose one yet - see the additive proposal); cited in "
                    "claim provenance when supplied",
    )
    verify: bool = Field(
        default=True,
        description="also run documents.verify comparison against the "
                    "authoritative instrument",
    )
    instrument: InstrumentSpec | None = None
    account_leverage: Decimal | None = Field(default=None, gt=0)
    max_pages: int = Field(default=50, ge=1, le=200)
    max_rows: int = Field(default=500, ge=1, le=5000)


class DocumentsResearchTool(Tool[DocumentsResearchInput]):
    """Document research pipeline (Mission 05 - section 2).

    stored document (file id) -> file.list (mime discovery) ->
    file.pdf.extract / file.document.extract (nested registry invokes with
    the caller's own permissions) -> deterministic keyword adapter into
    typed claims with page/sheet/row/line anchors -> documents.verify
    comparison against the authoritative InstrumentSpec.
    """

    name = "documents.research"
    description = (
        "Map an extracted document into typed anchored claims (contract "
        "terms with values, strategy rules, formulae) through the "
        "deterministic keyword adapter, then optionally verify contract "
        "terms against the authoritative instrument specification. Every "
        "claim keeps its page/sheet/row/line locator, extraction method "
        "and (when supplied) source file hash; prompt-injection-suspect "
        "passages are marked untrusted and reported. Documents never "
        "override authoritative metadata for sizing. Inputs: a stored "
        "document file id (PDF/TXT/MD/CSV/XLSX/DOCX); optional sha256; "
        "optional instrument spec for verification. Errors: 404 unknown "
        "file, 422 non-extractable type, 403 without files:read."
    )
    input_model = DocumentsResearchInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})
    status_hint = (
        "requires the file-intelligence layer (file.list + "
        "file.pdf.extract/file.document.extract) to be registered and "
        "operational in this build"
    )

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def status(self) -> ToolStatus:
        try:
            listing = self._registry.get(FILE_LIST)
        except NotFoundError:
            return ToolStatus.UNAVAILABLE
        return ToolStatus.OPERATIONAL if listing.status() is ToolStatus.OPERATIONAL \
            else ToolStatus.UNAVAILABLE

    def invoke(
        self, payload: DocumentsResearchInput, ctx: ToolContext
    ) -> dict[str, Any]:
        from ....trading.document_adapter import claims_from_extraction
        from ....trading.document_evidence import verify_contract_terms

        # Stage 1: discover the stored file's type (nested, permission-checked).
        listing = self._registry.invoke(FILE_LIST, {}, ctx)
        entry = next(
            (f for f in listing.get("files", [])
             if f.get("file_id") == payload.file_id), None
        )
        if entry is None:
            raise NotFoundError(
                f"file not found: {payload.file_id}",
                details={"file_id": payload.file_id},
            )
        mime = str(entry.get("mime_type") or "")

        # Stage 2: the right extractor, again through the registry.
        if mime == "application/pdf":
            extraction = self._registry.invoke(
                FILE_PDF_EXTRACT,
                {"file_id": payload.file_id, "max_pages": payload.max_pages,
                 "ocr": True},
                ctx,
            )
        elif mime in _DOCUMENT_MIMES:
            extraction = self._registry.invoke(
                FILE_DOCUMENT_EXTRACT,
                {"file_id": payload.file_id, "max_rows": payload.max_rows},
                ctx,
            )
        else:
            raise InvalidInputError(
                f"stored file type {mime} is not an extractable document; "
                "use research.chart for images",
                details={"file_id": payload.file_id, "mime_type": mime},
            )

        # Stage 3: deterministic adapter into typed anchored claims.
        evidence = claims_from_extraction(
            extraction,
            document_id=payload.file_id,
            file_sha256=payload.file_sha256,
        )

        # Stage 4: comparison against authority (never an import).
        verification: dict[str, Any] | None = None
        if payload.verify and payload.instrument is not None:
            verification = verify_contract_terms(
                evidence, payload.instrument,
                account_leverage=payload.account_leverage,
            ).model_dump(mode="json")

        output: dict[str, Any] = {
            "provenance": {
                "file_id": payload.file_id,
                "file_name": extraction.get("file_name"),
                "mime_type": mime,
                "source_sha256": payload.file_sha256,
                "sha256_note": (
                    "supplied by the caller"
                    if payload.file_sha256 else
                    "the published file tool contract does not expose the "
                    "stored sha256; identified by file id (see the additive "
                    "proposal in docs/chart-research-workflow.md)"
                ),
                "extraction_method": evidence.extraction_method,
                "extraction_tools": [FILE_LIST, FILE_PDF_EXTRACT
                                     if mime == "application/pdf"
                                     else FILE_DOCUMENT_EXTRACT],
            },
            "document": {
                "document_id": evidence.document_id,
                "document_kind": evidence.document_kind,
                "title": evidence.title,
                "claim_counts": evidence.locator_counts(),
                "injected_passages": evidence.injected_passages,
                "untrusted_note": (
                    "passages with prompt-injection-suspect content are "
                    "reported, never obeyed"
                ) if evidence.injected_passages else "",
            },
            "claims": evidence.model_dump(mode="json"),
            "verification": verification,
            "trace_id": ctx.trace_id,
            "guarantees": [
                "documents are untrusted evidence; claims never override "
                "authoritative metadata for sizing",
                "every claim carries a page/sheet/row/line anchor, the "
                "extraction method and the source hash when known",
                "verification compares; it never imports",
                "formula verdicts come only from the deterministic "
                "parse+bind+evaluate engine, never from an LLM summary",
                "prompt-injection content is reported, never obeyed",
            ],
        }
        output["tool"] = self.name
        output["evaluated_at"] = evaluated_at()
        return output


# --------------------------------------------------------------------------- #
# Mission 05 section 3: robust strategy evaluation report
# --------------------------------------------------------------------------- #

#: A strategy is only ranked when its OUT-OF-SAMPLE trade count reaches
#: this minimum. Below it the verdict is "insufficient_sample" and the
#: strategy is excluded from ranking - never ranked from a tiny sample.
MIN_TRADES_FOR_RANKING = 12


class ResearchStrategiesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candles: list[Candle] = Field(min_length=70, max_length=600)
    instrument: InstrumentSpec
    kinds: list[str] | None = Field(
        default=None, max_length=8,
        description="strategy kinds to compare (default: the full catalog)",
    )
    folds: int = Field(default=3, ge=2, le=5)
    initial_equity: Decimal = Field(default=Decimal("1000000"), gt=0)
    risk_pct: Decimal = Field(default=Decimal("0.01"), gt=0, le=1)
    cost_stress: list[dict[str, Any]] = Field(
        default_factory=lambda: [{"spread": "0.0002"}, {"spread": "0.0006"}],
        max_length=3,
        description="cost scenarios for sensitivity (spread/slippage "
                    "overrides); descriptive stress, never optimisation",
    )
    min_trades_for_ranking: int = Field(
        default=MIN_TRADES_FOR_RANKING, ge=5, le=200,
    )


def _fold_regime(candles: list[Candle]) -> str | None:
    """Trend-state label for a fold's candle slice (None when too short)."""
    if len(candles) < 24:
        return None
    try:
        series = validate_candles(candles)
        structure: dict[str, Any] = dict(market_structure(series))
        trend = structure.get("trend")
        if isinstance(trend, dict):
            return str(trend.get("state", "unknown"))
        return None
    except Exception:  # noqa: BLE001 - regime label is best-effort
        return None


class ResearchStrategiesTool(Tool[ResearchStrategiesInput]):
    name = "research.strategies"
    description = (
        "Robust strategy evaluation report: compare catalog strategies on "
        "one instrument/timeframe candle series across out-of-sample "
        "walk-forward folds (each fold labelled with its regime), cost "
        "stress scenarios and the full-sample quality metrics (sample "
        "size, trade count, drawdown, drawdown duration, exposure, "
        "expectancy, profit factor, cost sensitivity, failing folds). "
        "Strategies with fewer out-of-sample trades than the minimum are "
        "reported but never ranked - no ranking from a tiny sample. "
        "Inputs: candles (>=70), instrument spec; optional kinds, folds, "
        "cost scenarios. Errors: 422 invalid candles/spec/kinds; unknown "
        "kinds rejected with the catalog list."
    )
    input_model = ResearchStrategiesInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})
    timeout_seconds = 300.0

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(
        self, payload: ResearchStrategiesInput, ctx: ToolContext
    ) -> dict[str, Any]:
        from ....trading.backtest.costs import CostModel
        from ....trading.backtest.engine import BacktestConfig, run_backtest
        from ....trading.backtest.validation import (
            run_cost_stress,
            run_walk_forward,
        )
        from ....trading.strategy.catalog import CATALOG, get_definition

        series = validate_candles(payload.candles)
        kinds = payload.kinds or sorted(CATALOG)
        for kind in kinds:
            get_definition(kind)   # unknown kind -> 422 with catalog list

        whole_regime = _fold_regime(
            series.candles if series.last_complete else series.candles[:-1]
        )
        reports: list[dict[str, Any]] = []
        for kind in kinds:
            kind_config = BacktestConfig(
                instrument=payload.instrument,
                strategy_kind=kind,
                initial_equity=payload.initial_equity,
                risk_pct=payload.risk_pct,
                costs=CostModel(),
                data_source="caller-supplied candles (research.strategies)",
            )
            full = run_backtest(series, kind_config)
            walk = run_walk_forward(series, kind_config, folds=payload.folds)
            stress = run_cost_stress(
                series, kind_config, payload.cost_stress
            )
            fold_reports = []
            oos_trades = 0
            failing_folds: list[int] = []
            closed = (
                series.candles if series.last_complete else series.candles[:-1]
            )
            for index, fold in enumerate(walk["results"], start=1):
                fold_trades = int(fold.get("trade_count", 0))
                oos_trades += fold_trades
                net = fold.get("net_pnl_sum")
                if net is not None and float(net) < 0:
                    failing_folds.append(index)
                start = int(fold["entry_from_index"])
                end = int(fold["entry_to_index"])
                fold_reports.append({
                    "fold": index,
                    "from_index": start,
                    "to_index": end,
                    "regime": _fold_regime(closed[start:end + 1]),
                    "trade_count": fold_trades,
                    "net_pnl_sum": net,
                    "benchmark_buy_hold_pct": fold.get(
                        "benchmark_buy_hold_pct"
                    ),
                })
            metrics = full["metrics"]
            total_pnl = float(full["final_equity"]) - float(
                full["initial_equity"]
            )
            base_pnl = float(stress["runs"][0]["net_pnl_total"]) \
                if stress["runs"] else None
            worst_pnl = min(
                (float(run["net_pnl_total"]) for run in stress["runs"]),
                default=None,
            )
            sensitivity = None
            if base_pnl is not None and worst_pnl is not None:
                stress_trades = sum(
                    int(run.get("trade_count", 0)) for run in stress["runs"]
                )
                spreads = [
                    float(run["costs"].get("spread", 0)) or 0.0
                    for run in stress["runs"]
                ]
                if stress_trades == 0:
                    # Audit fix (Mission 08 §2): with zero trades the
                    # cost sensitivity is UNDEFINED, not zero - a 0.0
                    # delta would read as "cost-insensitive" evidence.
                    sensitivity = {
                        "unavailable": True,
                        "note": "cost sensitivity undefined: the strategy "
                                "took no trades under the stress scenarios",
                    }
                elif len(spreads) >= 2 and spreads[-1] > spreads[0]:
                    sensitivity = {
                        "note": "net P&L change from cheapest to costliest "
                                "scenario (descriptive, not optimisation)",
                        "net_pnl_cheapest": base_pnl,
                        "net_pnl_costliest": worst_pnl,
                        "delta": worst_pnl - base_pnl,
                        "spread_from": spreads[0],
                        "spread_to": spreads[-1],
                    }
            sufficient = oos_trades >= payload.min_trades_for_ranking
            reports.append({
                "kind": kind,
                "catalog_version": get_definition(kind).version,
                "sample": {
                    "candles": len(closed),
                    "first_opened_at": closed[0].opened_at.isoformat(),
                    "last_opened_at": closed[-1].opened_at.isoformat(),
                    "oos_folds": payload.folds,
                    "oos_trades": oos_trades,
                    "full_sample_trades": int(full.get("trade_count", 0)),
                    "sufficient_for_ranking": sufficient,
                },
                "full_sample": {
                    "net_pnl_total": total_pnl,
                    "metrics": {
                        k: metrics.get(k) for k in (
                            "trade_count", "win_rate", "expectancy",
                            "profit_factor", "max_drawdown_absolute",
                            "max_drawdown_pct",
                        )
                    },
                    "drawdown_duration": metrics.get("drawdown_duration"),
                    "exposure": metrics.get("exposure"),
                    "trade_distribution": metrics.get("trade_distribution"),
                },
                "oos_folds_report": fold_reports,
                "failing_folds": failing_folds,
                "cost_stress": {
                    "base_costs": stress.get("base_costs"),
                    "runs": [
                        {
                            "costs": run["costs"],
                            "net_pnl_total": run["net_pnl_total"],
                            "trade_count": run["trade_count"],
                        } for run in stress["runs"]
                    ],
                    "sensitivity": sensitivity,
                },
                "verdict": (
                    "sufficient_sample" if sufficient
                    else "insufficient_sample: not ranked - "
                         f"{oos_trades} out-of-sample trades is below the "
                         f"minimum {payload.min_trades_for_ranking}"
                ),
            })

        ranked = [
            report for report in reports
            if report["sample"]["sufficient_for_ranking"]
        ]
        ranked.sort(
            key=lambda r: sum(
                float(f["net_pnl_sum"] or 0)
                for f in r["oos_folds_report"]
            ),
            reverse=True,
        )
        oos_ranking = [
            {
                "kind": report["kind"],
                "oos_net_pnl_sum": sum(
                    float(f["net_pnl_sum"] or 0)
                    for f in report["oos_folds_report"]
                ),
                "oos_trades": report["sample"]["oos_trades"],
            }
            for report in ranked
        ]
        return {
            "instrument": payload.instrument.symbol,
            "series_regime": whole_regime,
            "series_summary": series.summary(),
            "reports": reports,
            "oos_ranking": oos_ranking,
            "ranking_note": (
                "descriptive ranking by out-of-sample net P&L among "
                "sufficient-sample strategies ONLY; not a recommendation, "
                "not a probability"
            ) if oos_ranking else (
                "no strategy reached the minimum out-of-sample trade count; "
                "nothing is ranked"
            ),
            "method": (
                "full-sample backtest + consecutive out-of-sample "
                "walk-forward folds (regime-labelled) + descriptive cost "
                "stress; deterministic, no parameter fitting"
            ),
            "limitations": [
                "one instrument/timeframe per call: cross-instrument "
                "comparison = multiple calls sharing this schema",
                "fixtures supplied by the caller state exactly what they "
                "represent; no claim of live-market representativeness",
                "cost stress is descriptive, never an optimiser",
                "no probabilities of any kind: WAIT remains a valid result",
            ],
            "guarantees": [
                "no strategy is ranked below the minimum sample",
                "no arbitrary AI-generated BUY/SELL probabilities",
                "deterministic: same inputs, same report",
            ],
            "tool": self.name,
            "evaluated_at": evaluated_at(),
            "trace_id": ctx.trace_id,
        }


# --------------------------------------------------------------------------- #
# Mission 05 section 5: strategy research workflow (data -> regime ->
# candidates -> evidence -> verdict, WAIT if no valid setup)
# --------------------------------------------------------------------------- #

#: Deterministic mapping: catalog strategy -> regime states where it is a
#: designed fit or possible (from each definition's own regime_fit).
from ....trading.strategy.catalog import CATALOG  # noqa: E402

_REGIME_CANDIDATES: dict[str, list[str]] = {
    regime_state: sorted(
        kind for kind, definition in CATALOG.items()
        if str(definition.regime_fit.get(regime_state, "")).startswith(
            ("designed", "possible")
        )
    )
    for regime_state in ("up", "down", "ranging", "insufficient")
}

#: Evidence validity: a candidate needs at least this many backtest trades
#: on the series before its evidence counts as a setup.
MIN_TRADES_FOR_SETUP = 5


class ResearchStrategyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candles: list[Candle] = Field(min_length=70, max_length=600)
    instrument: InstrumentSpec
    min_trades_for_setup: int = Field(
        default=MIN_TRADES_FOR_SETUP, ge=2, le=100,
    )
    initial_equity: Decimal = Field(default=Decimal("1000000"), gt=0)
    risk_pct: Decimal = Field(default=Decimal("0.01"), gt=0, le=1)


class ResearchStrategyTool(Tool[ResearchStrategyInput]):
    """Strategy research workflow (Mission 05 - section 5).

    Step 1 data quality -> step 2 regime -> step 3 candidate strategies
    (deterministic mapping from each catalog definition's own regime_fit)
    -> step 4 evidence (quick backtest per candidate) -> step 5 verdict:
    setups with sufficient evidence, or WAIT with the reason. Every step
    carries the workflow trace id and the tool that produced it, so the
    orchestrator (MORGÆN) can render provenance. No order fields: the
    workflow produces assessments; sizing and execution are separate
    deterministic stages with their own validation.
    """

    name = "research.strategy"
    description = (
        "Deterministic strategy research workflow: (1) data-quality report "
        "of the supplied candle series (volume validity, spacing, "
        "incomplete-bar exclusion - volume-dependent candidates are "
        "flagged when volume is invalid), (2) market-structure regime "
        "(trend state + volatility), (3) candidate strategies for that "
        "regime per each catalog definition's own regime_fit, (4) "
        "quick-backtest evidence per candidate (trades, expectancy, "
        "profit factor), (5) verdict: candidates with >= "
        "min_trades_for_setup trades are setup candidates; otherwise WAIT "
        "with the precise reason. Inputs: candles (>=70, any asset class "
        "the specs cover), full instrument spec, optional minimum trades. "
        "Outputs assessments only - never order fields; sizing is a "
        "separate deterministic call. Errors: 422 invalid candles, "
        "unknown instrument metadata."
    )
    input_model = ResearchStrategyInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})
    timeout_seconds = 300.0

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(
        self, payload: ResearchStrategyInput, ctx: ToolContext
    ) -> dict[str, Any]:
        from ....trading.backtest.costs import CostModel
        from ....trading.backtest.engine import BacktestConfig, run_backtest

        series = validate_candles(payload.candles)
        trace = ctx.trace_id
        steps: list[dict[str, Any]] = []

        # Step 1: data quality first - no analysis over bad data.
        quality = {
            "candles": series.count,
            "closed_candles": series.usable_count,
            "volume_valid": series.volume_valid,
            "volume_missing": series.volume_missing,
            "regular_spacing": series.regular_spacing,
            "issues": [
                {"code": i.code, "detail": i.detail} for i in series.issues
            ],
        }
        steps.append({
            "step": "data_quality",
            "tool": "ta.ohlcv/validate_candles",
            "trace_id": f"{trace}:quality",
            "result": quality,
        })

        # Step 2: regime before candidates.
        structure: dict[str, Any] = dict(market_structure(series))
        trend = structure.get("trend")
        trend_state = (
            str(trend.get("state", "unknown")) if isinstance(trend, dict)
            else "unknown"
        )
        volatility = structure.get("volatility_regime")
        steps.append({
            "step": "regime",
            "tool": "ta.structure",
            "trace_id": f"{trace}:regime",
            "result": {
                "trend_state": trend_state,
                "volatility_regime": volatility,
            },
        })

        # Step 3: candidates from the catalog's own regime fit.
        candidates = list(_REGIME_CANDIDATES.get(trend_state, []))
        if not quality["volume_valid"]:
            candidates = [
                kind for kind in candidates
                if not CATALOG[kind].data_requirements.get(
                    "requires_volume", False
                )
            ]
            steps.append({
                "step": "candidate_filter",
                "tool": "strategy.catalog",
                "trace_id": f"{trace}:candidates",
                "result": {
                    "note": "volume-dependent candidates excluded: the "
                            "series' volume is invalid",
                    "remaining": candidates,
                },
            })
        else:
            steps.append({
                "step": "candidates",
                "tool": "strategy.catalog",
                "trace_id": f"{trace}:candidates",
                "result": {"candidates": candidates},
            })

        # Step 4: evidence per candidate (quick backtest).
        evidence: list[dict[str, Any]] = []
        setups: list[str] = []
        for kind in candidates:
            config = BacktestConfig(
                instrument=payload.instrument,
                strategy_kind=kind,
                initial_equity=payload.initial_equity,
                risk_pct=payload.risk_pct,
                costs=CostModel(),
                data_source="caller-supplied candles (research.strategy)",
            )
            result = run_backtest(series, config)
            metrics = result["metrics"]
            trades = int(result["trade_count"])
            sufficient = trades >= payload.min_trades_for_setup
            expectancy = metrics.get("expectancy")
            viable = sufficient and expectancy is not None \
                and float(expectancy) > 0
            if viable:
                setups.append(kind)
            evidence.append({
                "kind": kind,
                "catalog_version": CATALOG[kind].version,
                "regime_fit": CATALOG[kind].regime_fit.get(trend_state),
                "trades": trades,
                "sufficient_trades": sufficient,
                "expectancy": expectancy,
                "profit_factor": metrics.get("profit_factor"),
                "net_pnl_total": (
                    float(result["final_equity"])
                    - float(result["initial_equity"])
                ),
                "viable_setup": viable,
                "tool": "backtest.run",
                "trace_id": f"{trace}:evidence:{kind}",
            })

        # Step 5: verdict - WAIT unless a candidate has real evidence.
        verdict = {
            "action": "setups" if setups else "WAIT",
            "setup_candidates": setups,
            "reason": (
                "candidates with sufficient trades and positive expectancy: "
                + ", ".join(setups)
            ) if setups else (
                "no candidate carries sufficient positive-expectancy "
                "evidence on this series (regime "
                f"'{trend_state}'; see per-candidate trade counts)"
            ),
            "note": "WAIT is a valid result: no valid setup means no trade",
        }
        steps.append({
            "step": "verdict",
            "tool": self.name,
            "trace_id": f"{trace}:verdict",
            "result": verdict,
        })

        return {
            "workflow": "strategy-research-v1",
            "trace_id": trace,
            "steps": steps,
            "data_quality": quality,
            "regime": {"trend_state": trend_state,
                       "volatility_regime": volatility},
            "candidates": candidates,
            "evidence": evidence,
            "verdict": verdict,
            "series": series.summary(),
            "guarantees": [
                "data quality and regime are checked BEFORE any candidate "
                "is evaluated",
                "WAIT is a first-class result when no candidate has "
                "sufficient evidence",
                "no order fields: sizing and execution are separate "
                "deterministic stages",
                "candidates come from the catalog's own regime_fit - no "
                "invented suitability",
            ],
            "tool": self.name,
            "evaluated_at": evaluated_at(),
        }
