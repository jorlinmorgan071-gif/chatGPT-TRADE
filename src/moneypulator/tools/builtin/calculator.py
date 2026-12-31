"""Safe arithmetic expression evaluator.

Deterministic, side-effect-free evaluation of user-supplied expressions using
a tokenizer + shunting-yard + RPN evaluator. ``eval``/``exec`` are never used,
so arbitrary code cannot be smuggled through an expression.

Supported:
- operators ``+ - * / % ** ^`` with Python-compatible precedence
  (``-2**2 == -4``), unary ``+/-``, parentheses and commas
- numbers, including scientific notation
- constants ``pi``, ``e``, ``tau``
- functions: sqrt, cbrt, ln, log, log2, exp, abs, floor, ceil, round,
  sin, cos, tan, min, max, pow
- caller-supplied variables (validated identifiers; cannot shadow builtins)
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from ...errors import InvalidInputError
from ...security.permissions import Permission
from ..types import Tool, ToolContext, ToolStatus


class CalculatorInput(BaseModel):
    expression: str = Field(min_length=1, max_length=500)
    variables: dict[str, float] = Field(default_factory=dict)


def _min(*args: float) -> float:
    return min(args)


def _max(*args: float) -> float:
    return max(args)


def _round(value: float, digits: float = 0) -> float:
    return round(value, int(digits))


def _log(*args: float) -> float:
    if len(args) == 1:
        return math.log10(args[0])
    return math.log(args[0], args[1])


_FUNCTIONS: dict[str, tuple[Any, set[int] | None]] = {
    # name -> (callable, allowed arities)
    "sqrt": (math.sqrt, {1}),
    "cbrt": (lambda x: math.copysign(abs(x) ** (1 / 3), x), {1}),
    "ln": (math.log, {1}),
    "log": (_log, {1, 2}),
    "log2": (math.log2, {1}),
    "exp": (math.exp, {1}),
    "abs": (abs, {1}),
    "floor": (math.floor, {1}),
    "ceil": (math.ceil, {1}),
    "round": (_round, {1, 2}),
    "sin": (math.sin, {1}),
    "cos": (math.cos, {1}),
    "tan": (math.tan, {1}),
    "min": (_min, None),  # None = any arity >= 1
    "max": (_max, None),
    "pow": (pow, {2}),
}

_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}

_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z_0-9]*$")

_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<number>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)
  | (?P<name>[A-Za-z_][A-Za-z_0-9]*)
  | (?P<op>\*\*|[-+*/%^(),])
    """,
    re.VERBOSE,
)

# Binary precedence (higher binds tighter). Unary +/- sits between ** and *,
# matching Python semantics (-2**2 == -4, 2 * -3 == 2 * (-3)).
_PRECEDENCE: dict[str, float] = {
    "+": 1, "-": 1, "*": 2, "/": 2, "%": 2,
    "u-": 3.5, "u+": 3.5,
    "**": 4,
}
_RIGHT_ASSOC = {"**", "u-", "u+"}


class CalculatorError(ValueError):
    """Malformed or unsafe expression (never an internal failure)."""


@dataclass
class _Token:
    kind: str  # "number" | "name" | "op" | "func"
    value: str
    arity: int = 0


def _tokenize(expression: str) -> list[_Token]:
    tokens: list[_Token] = []
    pos = 0
    while pos < len(expression):
        match = _TOKEN_RE.match(expression, pos)
        if match is None:
            raise CalculatorError(
                f"unexpected character at position {pos}: {expression[pos]!r}"
            )
        pos = match.end()
        if match.lastgroup == "ws":
            continue
        if match.lastgroup is None:
            raise CalculatorError(f"tokenisation failed at position {pos}")
        tokens.append(_Token(kind=match.lastgroup, value=match.group()))
    if not tokens:
        raise CalculatorError("empty expression")
    return tokens


def _to_rpn(tokens: list[_Token]) -> list[_Token]:
    output: list[_Token] = []
    stack: list[_Token] = []
    arg_counts: list[int] = []
    previous: _Token | None = None

    def pop_operator(incoming: str) -> None:
        incoming_prec = _PRECEDENCE[incoming]
        right_assoc = incoming in _RIGHT_ASSOC
        while stack:
            top = stack[-1]
            if top.kind == "op" and top.value in _PRECEDENCE:
                top_prec = _PRECEDENCE[top.value]
                if top_prec > incoming_prec or (top_prec == incoming_prec and not right_assoc):
                    output.append(stack.pop())
                    continue
            break

    for token in tokens:
        if token.kind == "number":
            output.append(token)
        elif token.kind == "name":
            if token.value in _FUNCTIONS:
                # Function names wait on the stack for their argument list.
                stack.append(token)
                arg_counts.append(0)
            else:
                # Constant or variable.
                output.append(token)
        elif token.value == ",":
            while stack and stack[-1].value != "(":
                output.append(stack.pop())
            if not stack or not arg_counts:
                raise CalculatorError("comma outside of a function call")
            arg_counts[-1] += 1
        elif token.value == "(":
            stack.append(token)
        elif token.value == ")":
            while stack and stack[-1].value != "(":
                output.append(stack.pop())
            if not stack:
                raise CalculatorError("unbalanced parentheses")
            stack.pop()
            if stack and stack[-1].kind == "name" and stack[-1].value in _FUNCTIONS:
                func = stack.pop()
                arity = arg_counts.pop() + 1
                allowed = _FUNCTIONS[func.value][1]
                if allowed is not None and arity not in allowed:
                    expected = "/".join(str(a) for a in sorted(allowed))
                    raise CalculatorError(
                        f"{func.value}() takes {expected} argument(s), got {arity}"
                    )
                output.append(_Token(kind="func", value=func.value, arity=arity))
        else:
            is_unary = token.value in {"-", "+"} and (
                previous is None
                or (previous.kind == "op" and previous.value != ")")
                or previous.value == "("
                or previous.value == ","
            )
            if is_unary:
                marker = "u-" if token.value == "-" else "u+"
                stack.append(_Token(kind="op", value=marker))
            else:
                op = "**" if token.value == "^" else token.value
                pop_operator(op)
                stack.append(_Token(kind="op", value=op))
        previous = token

    while stack:
        top = stack.pop()
        if top.value == "(":
            raise CalculatorError("unbalanced parentheses")
        if top.kind == "name" and top.value in _FUNCTIONS:
            raise CalculatorError(f"{top.value}() requires parentheses for a function call")
        output.append(top)
    return output


def _evaluate(rpn: list[_Token], variables: dict[str, float]) -> float:
    values: list[float] = []
    for token in rpn:
        if token.kind == "number":
            values.append(float(token.value))
        elif token.kind == "name":
            if token.value in _CONSTANTS:
                values.append(_CONSTANTS[token.value])
            elif token.value in variables:
                values.append(variables[token.value])
            else:
                raise CalculatorError(f"unknown variable: {token.value}")
        elif token.kind == "func":
            func, _ = _FUNCTIONS[token.value]
            arity = token.arity
            if len(values) < arity:
                raise CalculatorError(f"{token.value}() is missing arguments")
            args = [values.pop() for _ in range(arity)]
            args.reverse()
            try:
                values.append(func(*args))
            except (ValueError, OverflowError, ZeroDivisionError) as exc:
                raise CalculatorError(f"{token.value}() failed: {exc}") from exc
        else:  # operator
            if token.value in {"u-", "u+"}:
                if not values:
                    raise CalculatorError("malformed expression")
                top = values.pop()
                values.append(-top if token.value == "u-" else top)
                continue
            if len(values) < 2:
                raise CalculatorError("malformed expression")
            right = values.pop()
            left = values.pop()
            op = token.value
            if op == "+":
                values.append(left + right)
            elif op == "-":
                values.append(left - right)
            elif op == "*":
                values.append(left * right)
            elif op == "/":
                if right == 0:
                    raise CalculatorError("division by zero")
                values.append(left / right)
            elif op == "%":
                if right == 0:
                    raise CalculatorError("modulo by zero")
                values.append(left % right)
            elif op == "**":
                values.append(left ** right)
            else:
                raise CalculatorError(f"unknown operator: {op}")

    if len(values) != 1:
        raise CalculatorError("malformed expression")
    result = values[0]
    if not math.isfinite(result):
        raise CalculatorError("result is not a finite number")
    return result


def evaluate_expression(expression: str, variables: dict[str, float] | None = None) -> float:
    variables = variables or {}
    for name in variables:
        if not _NAME_RE.match(name):
            raise CalculatorError(f"invalid variable name: {name}")
        if name in _CONSTANTS or name in _FUNCTIONS:
            raise CalculatorError(f"cannot override built-in name: {name}")
    tokens = _tokenize(expression)
    rpn = _to_rpn(tokens)
    return _evaluate(rpn, variables)


class CalculatorTool(Tool[CalculatorInput]):
    """Deterministic arithmetic engine - the real computational backend for
    quantitative requests (Agent Zhimski builds on this)."""

    name = "math.evaluate"
    description = (
        "Evaluate an arithmetic expression (constants pi/e/tau; functions "
        "sqrt, cbrt, ln, log, log2, exp, abs, floor, ceil, round, sin, cos, "
        "tan, min, max, pow; caller variables). Deterministic, side-effect-free."
    )
    input_model = CalculatorInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: CalculatorInput, ctx: ToolContext) -> dict[str, Any]:
        try:
            value = evaluate_expression(payload.expression, payload.variables)
        except CalculatorError as exc:
            raise InvalidInputError(
                f"invalid expression: {exc}",
                details={"expression": payload.expression},
            ) from exc
        except (ValueError, OverflowError) as exc:
            raise InvalidInputError(
                f"cannot evaluate expression: {exc}",
                details={"expression": payload.expression},
            ) from exc
        return {"expression": payload.expression, "value": value}
