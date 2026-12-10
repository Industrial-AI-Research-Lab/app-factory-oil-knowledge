from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

MAX_LENGTH = 2000
MAX_DEPTH = 32
# Also bounds recursion: chained unary minus and a long "+"/"-" chain's
# left-deep eval tree both recurse one level per token, so this keeps them
# inside Python's default recursion limit too.
MAX_TOKENS = 400
FUNCTIONS = {
    "min": (2, 8),
    "max": (2, 8),
    "abs": (1, 1),
    "log": (1, 1),
    "exp": (1, 1),
    "sqrt": (1, 1),
    "interp": (5, 5),
}
# ASCII-only on purpose: Python's \s/\d are Unicode by default (would accept
# U+0085/Arabic-indic digits that JS's tokenizer rejects) while JS's \s
# accepts U+FEFF (BOM) that Python's would not — plain character classes
# plus re.ASCII make the two tokenizers agree on exactly the same inputs.
TOKEN = re.compile(
    r"[ \t\r\n]*(?:([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)"
    r"|([A-Za-z_][A-Za-z0-9_]*)|([-+*/^(),]))",
    re.ASCII,
)


class FormulaError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Formula:
    text: str
    node: tuple
    identifiers: frozenset[str]


def _invalid(message: str) -> FormulaError:
    return FormulaError("CALCULATOR_FORMULA_INVALID", message)


def _tokenize(text: str) -> list[tuple[str, Any]]:
    tokens, position = [], 0
    while position < len(text):
        if text[position:].strip(" \t\r\n") == "":
            break
        match = TOKEN.match(text, position)
        if match is None:
            raise _invalid(f"Unexpected character at {position}")
        number, name, symbol = match.groups()
        if number is not None:
            value = float(number)
            if not math.isfinite(value):
                raise _invalid("Number literal is out of range")
            tokens.append(("num", value))
        elif name is not None:
            tokens.append(("name", name))
        else:
            tokens.append(("op", symbol))
        if len(tokens) > MAX_TOKENS:
            raise _invalid(f"Formula has more than {MAX_TOKENS} tokens")
        position = match.end()
    tokens.append(("end", None))
    return tokens


class _Parser:
    def __init__(self, tokens: list[tuple[str, Any]]) -> None:
        self.tokens, self.index, self.depth, self.identifiers = tokens, 0, 0, set()

    def peek(self) -> tuple[str, Any]:
        return self.tokens[self.index]

    def take(self, kind: str, value: Any = None) -> Any:
        token = self.peek()
        if token[0] != kind or (value is not None and token[1] != value):
            raise _invalid(f"Unexpected token {token[1]!r}")
        self.index += 1
        return token[1]

    def expression(self) -> tuple:
        node = self.term()
        while self.peek() == ("op", "+") or self.peek() == ("op", "-"):
            node = ("bin", self.take("op"), node, self.term())
        return node

    def term(self) -> tuple:
        node = self.unary()
        while self.peek() == ("op", "*") or self.peek() == ("op", "/"):
            node = ("bin", self.take("op"), node, self.unary())
        return node

    def unary(self) -> tuple:
        if self.peek() == ("op", "-"):
            self.take("op")
            return ("neg", self.unary())
        return self.power()

    def power(self) -> tuple:
        node = self.atom()
        if self.peek() == ("op", "^"):
            self.take("op")
            return ("bin", "^", node, self.unary())
        return node

    def atom(self) -> tuple:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise _invalid("Formula is nested too deeply")
        try:
            kind, value = self.peek()
            if kind == "num":
                self.take("num")
                return ("num", value)
            if kind == "name":
                self.take("name")
                if self.peek() == ("op", "("):
                    return self.call(value)
                self.identifiers.add(value)
                return ("var", value)
            if (kind, value) == ("op", "("):
                self.take("op", "(")
                node = self.expression()
                self.take("op", ")")
                return node
            raise _invalid(f"Unexpected token {value!r}")
        finally:
            self.depth -= 1

    def call(self, name: str) -> tuple:
        if name not in FUNCTIONS:
            raise _invalid(f"Unknown function {name}")
        self.take("op", "(")
        arguments = [self.expression()]
        while self.peek() == ("op", ","):
            self.take("op")
            arguments.append(self.expression())
        self.take("op", ")")
        low, high = FUNCTIONS[name]
        if not low <= len(arguments) <= high:
            raise _invalid(f"{name} takes {low}..{high} arguments")
        return ("call", name, arguments)


def parse_formula(text: str) -> Formula:
    if not isinstance(text, str) or not text.strip(" \t\r\n"):
        raise _invalid("Formula must be a non-empty string")
    if len(text) > MAX_LENGTH:
        raise _invalid(f"Formula is longer than {MAX_LENGTH} characters")
    parser = _Parser(_tokenize(text))
    node = parser.expression()
    parser.take("end")
    return Formula(text, node, frozenset(parser.identifiers))


def _domain(message: str) -> FormulaError:
    return FormulaError("CALCULATOR_FORMULA_DOMAIN", message)


def _number(value: Any, what: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise _domain(f"{what} is not a finite number")
    return float(value)


def _interp(x: float, x0: float, y0: float, x1: float, y1: float) -> float:
    if x0 == x1 or not min(x0, x1) <= x <= max(x0, x1):
        raise _domain("interp is defined only inside the observed range")
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def _call(name: str, arguments: list[float]) -> float:
    if name == "min":
        return min(arguments)
    if name == "max":
        return max(arguments)
    if name == "abs":
        return abs(arguments[0])
    if name == "log":
        if arguments[0] <= 0:
            raise _domain("log requires a positive argument")
        return math.log(arguments[0])
    if name == "exp":
        try:
            return math.exp(arguments[0])
        except OverflowError:
            raise _domain("exp overflowed") from None
    if name == "sqrt":
        if arguments[0] < 0:
            raise _domain("sqrt requires a non-negative argument")
        return math.sqrt(arguments[0])
    return _interp(*arguments)


def _evaluate(node: tuple, values: dict[str, float]) -> float:
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "var":
        if node[1] not in values:
            raise _domain(f"No value for {node[1]}")
        return _number(values[node[1]], node[1])
    if kind == "neg":
        return _finite(-_evaluate(node[1], values))
    if kind == "call":
        return _finite(_call(node[1], [_evaluate(item, values) for item in node[2]]))
    _, op, left, right = node
    a, b = _evaluate(left, values), _evaluate(right, values)
    if op == "+":
        return _finite(a + b)
    if op == "-":
        return _finite(a - b)
    if op == "*":
        return _finite(a * b)
    if op == "/":
        if b == 0:
            raise _domain("Division by zero")
        return _finite(a / b)
    try:
        result = a**b
    except (OverflowError, ZeroDivisionError):
        raise _domain("Power is out of range") from None
    if isinstance(result, complex):
        raise _domain("Power of a negative base with a fractional exponent")
    return _finite(result)


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise _domain("Result is not finite")
    return value


def evaluate(formula: Formula, values: dict[str, Any]) -> float:
    return _evaluate(formula.node, values)
