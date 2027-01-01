# Zhimski↔Lin evidence adapter specification (Mission 10 §2)

**Spec version:** `evidence-adapter/1.0`
**Owner of this spec:** Zhimski (`agent/zhimski-intelligence`)
**Counterparty:** Lin (`agent/lin-platform`) — the specialist-evidence
consumer. **Not implemented on either branch** (mission boundary: no
integration mutations; the adapter ships with the unified candidate the
owner assembles). This document is the contract the adapter must satisfy;
the round-trip tests that pin it run in
`tests/test_evidence_adapter_m10.py`.

---

## 1. Mapping (strict, versioned, field-exact)

| Zhimski (domain, unchanged) | Lin `SpecialistEvidence` | Rule |
|---|---|---|
| `observed_facts: list[str]` | `observed_facts: list[str]` | 1:1, verbatim, order-preserving |
| `calculations: list[str]` | `deterministic_calculations: list[str]` | 1:1, verbatim, order-preserving — **the ONLY renamed field** |
| `interpretations: list[str]` | `interpretations: list[str]` | 1:1 |
| `hypotheses: list[str]` | `hypotheses: list[str]` | 1:1 |
| `missing_inputs: list[str]` | `missing_inputs: list[str]` | 1:1 |

**No rename, no global alias, and no field is added inside Zhimski's
domain** (verified: `Decision.evidence` keeps `calculations`). The
mapping happens ONLY at the integration boundary adapter, once, in one
direction (Zhimski→Lin specialist answers). Lin's extra fields
(`tool_references`, `quality`, `veto`, `veto_reason`) are platform-owned
and **out of scope** for the adapter: it never fabricates them (quality
is runtime-derived on Lin's side; veto belongs to the risk guardian).

## 2. Validation rules (fail closed)

The adapter rejects — with a precise `evidence_adapter_rejected` error
carrying the violation list — rather than coercing:

1. **Type:** each field must be a list of strings. Non-string items,
   null (where the source defines non-optional lists), or objects
   fail closed. Empty lists are VALID (see §3).
2. **Unknown fields:** payload keys outside the Zhimski vocabulary fail
   closed (no silent dropping). The adapter's input is the Zhimski
   evidence object exactly as my tools emit it.
3. **No empty-string items** (an empty observation is meaningless);
   whitespace-only items are trimmed and rejected if empty afterwards.
4. **No duplicates lost:** the adapter is lossless — every input item
   must appear in the output exactly once; items are never merged,
   deduplicated or summarised. Duplicated input items are preserved
   duplicated (the source's wording is evidence).

## 3. Null/empty semantics

- Zhimski's evidence lists are **never null** (models default to empty
  lists). An explicit `null` in a hand-crafted payload → reject (rule 1).
- Empty list → empty list (an absence of observations is a valid
  finding, not an error).
- **Unavailability stays unavailability:** Zhimski's *unavailable
  metrics* live in dedicated notes/fields (e.g. cost-stress
  `{"unavailable": true}`; null statistics) — the adapter never
  converts an unavailable metric into a numeric `0` observation, and
  never invents a calculation to fill an empty
  `deterministic_calculations` list.

## 4. Numeric precision and provenance

- `calculations` items are **already-rendered strings** produced by the
  deterministic engines (Decimal inside, `str()` at the boundary — the
  platform's documented conversion point). The adapter does not parse,
  re-round, re-format or otherwise touch numeric content: verbatim copy.
- Provenance preserved: each item keeps the producing tool's own
  attribution embedded in its text (e.g. "deterministic structure over
  persisted candles: trend state up (screenshot contributed nothing)").
  The adapter adds NO claims, no model ids, no timestamps — Lin's
  specialist layer owns those.

## 5. Source identifiers

The adapter operates on one Zhimski tool output at a time; the caller
(Lin's specialist runtime) supplies its own `tool_references` from the
tool-execution trace rows — the adapter does not synthesize them. The
spec requires: the adapter's output identifies the source tool name +
trace_id (already present in every Zhimski tool output: `tool`,
`evaluated_at`, `trace_id`) and passes them through unchanged.

## 6. Backwards-compatibility policy

- `evidence-adapter/1.0` maps exactly the five fields above. A future
  Zhimski evidence-field addition is **ignored** by 1.0 only if
  annotated additive; otherwise the adapter version bumps to 2.0 and
  the new field gets an explicit mapping decision — never a silent drop.
- Renaming a Zhimski field (breaking) requires a deprecation cycle:
  2.0 emits both for one release, 3.0 removes.
- Lin's consumer is `extra="ignore"` on `SpecialistEvidence` — additive
  adapter output fields are safe for him; removals are not.

## 7. Candidate-side contract tests (already on this branch)

`tests/test_evidence_adapter_m10.py`:
- round-trip meaning preservation (every item present exactly once,
  no invention, no loss);
- `calculations → deterministic_calculations` and the four identity
  fields;
- malformed payloads (null, non-string, unknown-field, empty-string)
  **fail closed** with the violation named;
- empty lists valid;
- Zhimski's domain vocabulary unchanged (no alias inside the domain);
- `strategy_name` required only in the mission-creation schema.
