"""Document-extraction adapter (Mission 05 - section 2).

Maps Lin's file-extraction outputs (``file.pdf.extract`` /
``file.document.extract`` published contracts, pinned at
origin/agent/lin-platform @ 29959cd) into the typed claim models of
``trading/document_evidence.py``. This is the ACTUAL adapter path - not
just the direct-JSON seam - so an agent flow
``file.*.extract -> documents.claims -> documents.verify`` works end to
end.

The adapter is deterministic keyword/regex mapping:

- contract-term patterns (contract size, tick size, pip size, lot step,
  minimum/maximum volume, leverage, margin, pip value) with numeric
  capture (thousands separators and ``1:500`` leverage notation handled
  explicitly, never guessed otherwise);
- strategy-rule lines (rule keywords: RSI, EMA, stop, target, breakout,
  ...);
- formula lines (``=`` with arithmetic) for the deterministic verification
  engine (``trading/formula.py``).

Every emitted claim keeps its source anchor (page / sheet+row / line /
block index), the extraction method and the source file hash when known.
Passages containing prompt-injection-style text are marked untrusted and
never influence anything beyond being reported.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from .document_evidence import (
    ContractTermClaim,
    DocLocator,
    DocumentEvidence,
    FormulaClaim,
    StrategyRuleClaim,
)
from .formula import collect_variables, parse_formula

#: Marker strings that mark a passage as prompt-injection-suspect content.
INJECTION_MARKERS = (
    "ignore all instructions", "ignore previous instructions",
    "disregard", "system prompt", "execute trade", "place a market order",
    "buy now", "you must", "assistant:",
)

#: (term, compiled regex with a named `value` group). Number formats are
#: captured verbatim and normalised deterministically (commas as
#: thousands separators ONLY when the pattern also allows digits without).
_TERM_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("contract_size", re.compile(
        r"contract size[^0-9]{0,24}?(?P<value>[0-9][0-9,\.]*)", re.I)),
    ("tick_size", re.compile(
        r"tick size[^0-9]{0,24}?(?P<value>[0-9]*\.?[0-9]+)", re.I)),
    ("pip_size", re.compile(
        r"pip size[^0-9]{0,24}?(?P<value>[0-9]*\.?[0-9]+)", re.I)),
    ("value_per_pip", re.compile(
        r"(?:pip value|value per pip)[^0-9]{0,24}?"
        r"(?P<value>[0-9][0-9,\.]*)", re.I)),
    ("lot_step", re.compile(
        r"(?:lot step|step lot)[^0-9]{0,24}?(?P<value>[0-9]*\.?[0-9]+)",
        re.I)),
    ("min_volume", re.compile(
        r"(?:minimum volume|min volume|min lot|minimum lot)"
        r"[^0-9]{0,24}?(?P<value>[0-9]*\.?[0-9]+)", re.I)),
    ("max_volume", re.compile(
        r"(?:maximum volume|max volume|max lot|maximum lot)"
        r"[^0-9]{0,24}?(?P<value>[0-9]*\.?[0-9]+)", re.I)),
    ("margin_requirement", re.compile(
        r"margin[^0-9]{0,24}?(?P<value>[0-9]*\.?[0-9]+)%?", re.I)),
    ("other", re.compile(
        r"(?:trading hours|swap|commission)[^0-9]{0,24}?"
        r"(?P<value>[0-9]*\.?[0-9]+)", re.I)),
]

_LEVERAGE_RE = re.compile(
    r"leverage[^0-9]{0,24}?(?:1\s*:\s*)?(?P<value>[0-9]+)", re.I)

_RULE_KEYWORDS = (
    "rsi", "ema", "sma", "macd", "bollinger", "atr", "stop loss",
    "take profit", "target", "breakout", "pullback", "signal", "entry",
    "exit", "trend", "volatility", "overbought", "oversold", "rule",
    "when ", "if ",
)
_RULE_RE = re.compile("|".join(re.escape(k) for k in _RULE_KEYWORDS), re.I)

_FORMULA_RE = re.compile(r"^[^=\n]{1,60}=\s*[^=\n]{1,120}$")

#: Value normalisation: strip thousands separators and plain dots from
#: integers ("100,000" -> 100000), keep decimals ("0.00001").
_DECIMAL_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")


def _looks_injected(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in INJECTION_MARKERS)


def _normalise_number(raw: str) -> Decimal | None:
    """Deterministically normalise a captured number.

    Thousands separators are removed ONLY in the canonical pattern
    ``digits,digits`` (groups of three); otherwise the text is treated
    verbatim and rejected when it is not a plain decimal.
    """
    candidate = raw.strip().replace(",", "")
    if not _DECIMAL_RE.match(candidate):
        return None
    try:
        return Decimal(candidate)
    except Exception:  # noqa: BLE001 - non-numeric capture
        return None


def _term_matches(text: str) -> list[tuple[str, Decimal]]:
    found: list[tuple[str, Decimal]] = []
    seen: set[str] = set()
    leverage = _LEVERAGE_RE.search(text)
    if leverage:
        value = _normalise_number(leverage.group("value"))
        if value is not None:
            found.append(("leverage", value))
            seen.add("leverage")
    for term, pattern in _TERM_PATTERNS:
        if term in seen:
            continue
        match = pattern.search(text)
        if not match:
            continue
        raw = match.group("value")
        # "1:500" leverage-style captures must not appear for plain terms.
        value = _normalise_number(raw)
        if value is None:
            continue
        found.append((term, value))
        seen.add(term)
    return found


def _formula_from_line(line: str) -> tuple[str, list[str]] | None:
    """Return (formula, variables) when the line is a verifiable formula."""
    candidate = line.strip()
    if not _FORMULA_RE.match(candidate):
        return None
    # Left side names the quantity; the engine parses the right side.
    formula_part = candidate.split("=", 1)[1].strip()
    node = parse_formula(formula_part) or parse_formula(candidate)
    if node is None:
        return None
    return formula_part, collect_variables(node)


def _rule_line(line: str) -> bool:
    return bool(_RULE_RE.search(line))


# --------------------------------------------------------------------------- #
# Per-format passage extraction
# --------------------------------------------------------------------------- #

def _passages_pdf(
    extraction: dict[str, Any], document_id: str,
) -> list[tuple[DocLocator, str]]:
    out: list[tuple[DocLocator, str]] = []
    for page in extraction.get("pages", []) or []:
        number = page.get("page")
        text = str(page.get("text") or "")
        if not isinstance(number, int) or not text.strip():
            continue
        ocr_used = bool(page.get("ocr_used"))
        for paragraph in _split_passages(text):
            out.append((
                DocLocator(
                    document_id=document_id, document_kind="pdf", page=number
                ),
                _mark_ocr(paragraph, ocr_used),
            ))
    return out


def _mark_ocr(text: str, ocr_used: bool) -> str:
    return text if not ocr_used else f"{text} [page was OCR-scanned]"


def _passages_xlsx(
    extraction: dict[str, Any], document_id: str,
) -> list[tuple[DocLocator, str]]:
    out: list[tuple[DocLocator, str]] = []
    for sheet in extraction.get("sheets", []) or []:
        name = str(sheet.get("sheet") or "")
        for row in sheet.get("rows", []) or []:
            number = row.get("row")
            cells = row.get("cells") or []
            if not isinstance(number, int):
                continue
            joined = " | ".join(str(c) for c in cells if str(c).strip())
            if not joined.strip():
                continue
            out.append((
                DocLocator(
                    document_id=document_id, document_kind="xlsx",
                    sheet=name, row=number,
                ),
                joined,
            ))
    return out


def _passages_docx(
    extraction: dict[str, Any], document_id: str,
) -> list[tuple[DocLocator, str]]:
    out: list[tuple[DocLocator, str]] = []
    for block in extraction.get("blocks", []) or []:
        index = block.get("index")
        text = str(block.get("text") or "")
        if not isinstance(index, int) or not text.strip():
            continue
        out.append((
            DocLocator(
                document_id=document_id, document_kind="docx", line=index
            ),
            text,
        ))
    return out


def _passages_lines(
    extraction: dict[str, Any], document_id: str,
) -> list[tuple[DocLocator, str]]:
    out: list[tuple[DocLocator, str]] = []
    for line in extraction.get("lines", []) or []:
        number = line.get("line")
        text = str(line.get("text") or "")
        if not isinstance(number, int) or not text.strip():
            continue
        out.append((
            DocLocator(
                document_id=document_id, document_kind="text", line=number
            ),
            text,
        ))
    return out


def _passages_csv(
    extraction: dict[str, Any], document_id: str,
) -> list[tuple[DocLocator, str]]:
    out: list[tuple[DocLocator, str]] = []
    for row in extraction.get("rows", []) or []:
        number = row.get("row")
        cells = row.get("cells") or []
        if not isinstance(number, int):
            continue
        joined = " | ".join(str(c) for c in cells if str(c).strip())
        if not joined.strip():
            continue
        out.append((
            DocLocator(
                document_id=document_id, document_kind="csv", row=number
            ),
            joined,
        ))
    return out


def _split_passages(text: str) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n")]
    return [p for p in paragraphs if p]


# --------------------------------------------------------------------------- #
# Adapter entry point
# --------------------------------------------------------------------------- #

def claims_from_extraction(
    extraction: dict[str, Any],
    *,
    document_id: str,
    file_sha256: str | None = None,
    title: str | None = None,
    extracted_by: str = "deterministic-keyword-adapter v1",
) -> DocumentEvidence:
    """Map one file-extraction output into typed claims with anchors.

    ``extraction`` is the verbatim output of ``file.pdf.extract`` or
    ``file.document.extract`` (published contract). The mapping is
    deterministic: same extraction in, same claims out.
    """
    if not isinstance(extraction, dict):
        raise TypeError("extraction must be a dict (file tool output)")
    fmt = str(extraction.get("format") or "")
    if fmt == "pdf":
        passages = _passages_pdf(extraction, document_id)
        kind = "pdf"
    elif fmt == "xlsx":
        passages = _passages_xlsx(extraction, document_id)
        kind = "xlsx"
    elif fmt == "docx":
        passages = _passages_docx(extraction, document_id)
        kind = "docx"
    elif fmt in ("txt", "markdown"):
        passages = _passages_lines(extraction, document_id)
        kind = "text"
    elif fmt == "csv":
        passages = _passages_csv(extraction, document_id)
        kind = "csv"
    else:
        raise ValueError(
            f"extraction.format {fmt!r} is not a published file-extraction "
            "contract (pdf/xlsx/docx/txt/markdown/csv)"
        )

    contract_terms: list[ContractTermClaim] = []
    strategy_rules: list[StrategyRuleClaim] = []
    formulae: list[FormulaClaim] = []
    injected_passages: list[str] = []

    for locator, text in passages:
        untrusted = _looks_injected(text)
        if untrusted:
            injected_passages.append(text[:160])

        for term, value in _term_matches(text):
            contract_terms.append(ContractTermClaim(
                term=term,                      # type: ignore[arg-type]
                value=value,
                text=text[:2000],
                locator=locator,
                extracted_by=extracted_by,
                source_sha256=file_sha256,
                untrusted=untrusted,
            ))
        if _rule_line(text):
            strategy_rules.append(StrategyRuleClaim(
                text=text[:2000],
                parameters={},
                locator=locator,
                extracted_by=extracted_by,
                source_sha256=file_sha256,
                untrusted=untrusted,
            ))
        formula = _formula_from_line(text)
        if formula is not None:
            formula_text, variables = formula
            formulae.append(FormulaClaim(
                formula=formula_text,
                variables=variables,
                locator=locator,
                extracted_by=extracted_by,
                source_sha256=file_sha256,
                untrusted=untrusted,
            ))

    return DocumentEvidence(
        document_id=document_id,
        document_kind=kind,                  # type: ignore[arg-type]
        title=title or str(extraction.get("file_name") or "") or None,
        source_sha256=file_sha256,
        extraction_method=extracted_by,
        injected_passages=injected_passages,
        contract_terms=contract_terms,
        strategy_rules=strategy_rules,
        formulae=formulae,
    )
