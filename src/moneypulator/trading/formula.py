"""Deterministic formula verification engine (Mission 05 - section 2).

A real symbolic/numeric validation engine - deliberately minimal and safe:

- recursive-descent parser over a whitelisted grammar (numbers, identifiers,
  ``+ - * / ^`` and parentheses) - no ``eval``, no name lookup in any
  namespace, no attribute access, nothing from the outside world executes;
- evaluation in ``Decimal`` with explicit variable bindings supplied by
  the caller (or derived from authoritative instrument metadata);
- verdicts are honest: a formula that parses and binds is *computable*;
  one whose computed value equals an authoritative quantity is reported as
  matching that authority. NOTHING is claimed about formulas that merely
  appear in a document: an unparseable or unbindable formula stays
  explicitly unverified, and no LLM summary is ever treated as proof.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, DivisionByZero, InvalidOperation, Overflow
from typing import Literal

from .units import D

FormulaVerdict = Literal[
    "computable",                # parsed + bound + evaluated deterministically
    "matches_authoritative_value",  # computed value equals an authority figure
    "unverifiable_variables",    # identifiers without bindings
    "unparseable",               # not in the whitelisted grammar
    "evaluation_error",          # e.g. division by zero, overflow
]


#: Operators the grammar permits (nothing else is parsed).
_OPERATORS = ("+", "-", "*", "/", "^")

#: Function-free grammar: numbers, identifiers, binary ops, parentheses.

MAX_FORMULA_LENGTH = 200
MAX_TOKENS = 64


class _Token:
    __slots__ = ("kind", "value")

    def __init__(self, kind: str, value: str) -> None:
        self.kind = kind          # number | ident | op | lparen | rparen | end
        self.value = value


def _tokenize(text: str) -> list[_Token] | None:
    tokens: list[_Token] = []
    index = 0
    while index < len(text):
        ch = text[index]
        if ch in " \t":
            index += 1
            continue
        if ch.isdigit() or (ch == "." and index + 1 < len(text)
                             and text[index + 1].isdigit()):
            start = index
            while index < len(text) and (text[index].isdigit() or text[index] == "."):
                index += 1
            tokens.append(_Token("number", text[start:index]))
            continue
        if ch.isalpha() or ch == "_":
            start = index
            while index < len(text) and (text[index].isalnum() or text[index] == "_"):
                index += 1
            tokens.append(_Token("ident", text[start:index]))
            continue
        if ch in "+-*/^":
            tokens.append(_Token("op", ch))
            index += 1
            continue
        if ch == "(":
            tokens.append(_Token("lparen", ch))
            index += 1
            continue
        if ch == ")":
            tokens.append(_Token("rparen", ch))
            index += 1
            continue
        return None      # any other character: not in the grammar
    tokens.append(_Token("end", ""))
    return tokens


# AST nodes (closed set; nothing user-controlled is ever instantiated)
@dataclass(frozen=True)
class _Number:
    value: Decimal


@dataclass(frozen=True)
class _Variable:
    name: str


@dataclass(frozen=True)
class _Binary:
    op: str
    left: object
    right: object


@dataclass(frozen=True)
class _Unary:
    op: str
    operand: object


class _Parser:
    """Recursive-descent parser: expr -> term -> factor -> power -> atom."""

    def __init__(self, tokens: list[_Token]) -> None:
        self._tokens = tokens
        self._pos = 0

    def _peek(self) -> _Token:
        return self._tokens[self._pos]

    def _next(self) -> _Token:
        token = self._tokens[self._pos]
        self._pos += 1
        return token

    def parse(self) -> object | None:
        node = self._expr()
        if node is None or self._peek().kind != "end":
            return None
        return node

    def _expr(self) -> object | None:
        node = self._term()
        if node is None:
            return None
        while self._peek().kind == "op" and self._peek().value in "+-":
            op = self._next().value
            right = self._term()
            if right is None:
                return None
            node = _Binary(op, node, right)
        return node

    def _term(self) -> object | None:
        node = self._factor()
        if node is None:
            return None
        while self._peek().kind == "op" and self._peek().value in "*/":
            op = self._next().value
            right = self._factor()
            if right is None:
                return None
            node = _Binary(op, node, right)
        return node

    def _factor(self) -> object | None:
        if self._peek().kind == "op" and self._peek().value in "+-":
            op = self._next().value
            operand = self._factor()
            if operand is None:
                return None
            return _Unary(op, operand)
        return self._power()

    def _power(self) -> object | None:
        node = self._atom()
        if node is None:
            return None
        if self._peek().kind == "op" and self._peek().value == "^":
            self._next()
            exponent = self._factor()   # right-associative
            if exponent is None:
                return None
            return _Binary("^", node, exponent)
        return node

    def _atom(self) -> object | None:
        token = self._next()
        if token.kind == "number":
            try:
                return _Number(D(token.value))
            except InvalidOperation:
                return None
        if token.kind == "ident":
            return _Variable(token.value)
        if token.kind == "lparen":
            node = self._expr()
            if node is None:
                return None
            if self._next().kind != "rparen":
                return None
            return node
        return None


def parse_formula(text: str) -> object | None:
    """Parse a formula string into the whitelisted AST (None = invalid)."""
    if not text or len(text) > MAX_FORMULA_LENGTH:
        return None
    tokens = _tokenize(text)
    if tokens is None or len(tokens) > MAX_TOKENS:
        return None
    return _Parser(tokens).parse()


def collect_variables(node: object) -> list[str]:
    """Free identifiers in an AST (sorted, unique)."""
    found: set[str] = set()

    def walk(current: object) -> None:
        if isinstance(current, _Variable):
            found.add(current.name)
        elif isinstance(current, _Binary):
            walk(current.left)
            walk(current.right)
        elif isinstance(current, _Unary):
            walk(current.operand)

    walk(node)
    return sorted(found)


def evaluate_formula(
    node: object, bindings: Mapping[str, Decimal | float | int | str],
) -> Decimal | None:
    """Evaluate the AST with explicit bindings (None = evaluation error)."""
    try:
        return _eval(node, {k: D(v) for k, v in bindings.items()})
    except (DivisionByZero, InvalidOperation, Overflow, ZeroDivisionError):
        return None


def _eval(node: object, bindings: dict[str, Decimal]) -> Decimal:
    if isinstance(node, _Number):
        return node.value
    if isinstance(node, _Variable):
        if node.name not in bindings:
            raise InvalidOperation(f"unbound identifier: {node.name}")
        return bindings[node.name]
    if isinstance(node, _Unary):
        value = _eval(node.operand, bindings)
        return -value if node.op == "-" else value
    if isinstance(node, _Binary):
        left = _eval(node.left, bindings)
        right = _eval(node.right, bindings)
        if node.op == "+":
            return left + right
        if node.op == "-":
            return left - right
        if node.op == "*":
            return left * right
        if node.op == "/":
            if right == 0:
                raise DivisionByZero("division by zero")
            return left / right
        if node.op == "^":
            if right == int(right) and right >= 0 and right < 64:
                return left ** int(right)
            raise InvalidOperation("exponent must be a small non-negative integer")
    raise InvalidOperation(f"unknown node: {node!r}")


@dataclass(frozen=True)
class FormulaVerification:
    """Honest verdict for one formula claim."""

    formula: str
    verdict: FormulaVerdict
    computed: Decimal | None
    variables: list[str]
    unbound: list[str]
    matched_authority: str | None
    note: str


def verify_formula(
    formula: str,
    bindings: Mapping[str, Decimal | float | int | str],
    *,
    authorities: dict[str, Decimal] | None = None,
    tolerance: Decimal = Decimal("1e-12"),
) -> FormulaVerification:
    """Full deterministic verdict for one formula string.

    ``bindings`` supply numeric values for the formula's identifiers
    (callers derive them from authoritative metadata). ``authorities`` maps
    authoritative quantity names to their values; when the computed value
    equals one of them the verdict upgrades to matches_authoritative_value
    (a genuine numeric cross-check, not an LLM opinion).
    """
    node = parse_formula(formula)
    if node is None:
        return FormulaVerification(
            formula=formula, verdict="unparseable", computed=None,
            variables=[], unbound=[], matched_authority=None,
            note="formula is not in the whitelisted grammar (numbers, "
                "identifiers, + - * / ^ and parentheses); verification is "
                "never faked",
        )
    variables = collect_variables(node)
    unbound = [name for name in variables if name not in bindings]
    if unbound:
        return FormulaVerification(
            formula=formula, verdict="unverifiable_variables", computed=None,
            variables=variables, unbound=unbound, matched_authority=None,
            note="identifiers without authoritative bindings: "
                 + ", ".join(unbound),
        )
    computed = evaluate_formula(node, bindings)
    if computed is None:
        return FormulaVerification(
            formula=formula, verdict="evaluation_error", computed=None,
            variables=variables, unbound=[], matched_authority=None,
            note="deterministic evaluation failed (e.g. division by zero "
                "or an out-of-grammar exponent); no value is reported",
        )
    matched: str | None = None
    if authorities:
        for name, value in authorities.items():
            delta = abs(computed - value)
            scale = max(abs(value), Decimal(1))
            if delta / scale <= tolerance:
                matched = name
                break
    if matched is not None and authorities is not None:
        return FormulaVerification(
            formula=formula,
            verdict="matches_authoritative_value", computed=computed,
            variables=variables, unbound=[], matched_authority=matched,
            note=f"deterministic evaluation reproduces the authoritative "
                 f"'{matched}' value {authorities[matched]} exactly "
                 f"(relative tolerance {tolerance})",
        )
    return FormulaVerification(
        formula=formula, verdict="computable", computed=computed,
        variables=variables, unbound=[], matched_authority=None,
        note="formula parses and binds; the value is deterministic "
            "arithmetic over the supplied bindings. Correctness against "
            "authority is only claimed when matched above",
    )
