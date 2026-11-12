"""Recalculate formula values.

openpyxl stores formulas without their results, so the parser computes values
itself. A small recursive-descent parser turns formula tokens into a Python
expression using Excel's operator precedence:

    comparison  <  &  <  + -  <  * /  <  ^  <  unary -  <  %

It covers arithmetic, comparisons and common functions. Anything else (lookups,
text functions, dynamic references, external links) raises Unsupported or
ExcelError; the parser then records the value as unknown but keeps the cell's
dependencies.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from openpyxl.formula.tokenizer import Token, Tokenizer

from tieout.parser.refs import parse_reference


class Unsupported(Exception):
    """The formula uses something the evaluator does not implement."""


class ExcelError(Exception):
    """An Excel-style error such as #DIV/0! or #REF!."""


def _flat(args) -> list:
    out = []
    for a in args:
        out.extend(_flat(a) if isinstance(a, list) else [a])
    return out


def _nums(args) -> list[float]:
    return [float(x) for x in _flat(args) if isinstance(x, (int, float)) and not isinstance(x, bool)]


def _average(*args):
    vals = _nums(args)
    if not vals:
        raise ExcelError("#DIV/0!")
    return sum(vals) / len(vals)


def _round(x, digits=0):
    factor = 10 ** int(digits)
    return math.copysign(math.floor(abs(x) * factor + 0.5) / factor, x)  # half away from zero, like Excel


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "SUM": lambda *a: sum(_nums(a)),
    "AVERAGE": _average,
    "MIN": lambda *a: min(_nums(a), default=0.0),
    "MAX": lambda *a: max(_nums(a), default=0.0),
    "COUNT": lambda *a: float(len(_nums(a))),
    "PRODUCT": lambda *a: math.prod(_nums(a)),
    "ABS": abs,
    "ROUND": _round,
    "SQRT": math.sqrt,
    "AND": lambda *a: all(_flat(a)),
    "OR": lambda *a: any(_flat(a)),
    "NOT": lambda x: not x,
}
COMPARE = {"=": "==", "<>": "!=", "<": "<", ">": ">", "<=": "<=", ">=": ">="}


class _Compiler:
    def __init__(self, tokens, own_sheet: str, names: dict[str, str] | None) -> None:
        self.t = tokens
        self.i = 0
        self.sheet = own_sheet
        self.names = names

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def is_op(self, kind, values) -> bool:
        tok = self.peek()
        return tok is not None and tok.type == kind and tok.value in values

    def expr(self) -> str:
        left = self.concat()
        while self.is_op(Token.OP_IN, COMPARE):
            op = COMPARE[self.take().value]
            left = f"({left}{op}{self.concat()})"
        return left

    def concat(self) -> str:
        left = self.additive()
        if self.is_op(Token.OP_IN, {"&"}):
            raise Unsupported("text concatenation")
        return left

    def additive(self) -> str:
        left = self.term()
        while self.is_op(Token.OP_IN, {"+", "-"}):
            op = self.take().value
            left = f"({left}{op}{self.term()})"
        return left

    def term(self) -> str:
        left = self.power()
        while self.is_op(Token.OP_IN, {"*", "/"}):
            op = self.take().value
            left = f"({left}{op}{self.power()})"
        return left

    def power(self) -> str:
        left = self.unary()
        while self.is_op(Token.OP_IN, {"^"}):  # left-associative in Excel
            self.take()
            left = f"({left}**{self.unary()})"
        return left

    def unary(self) -> str:
        if self.is_op(Token.OP_PRE, {"-"}):
            self.take()
            return f"(-{self.unary()})"
        if self.is_op(Token.OP_PRE, {"+"}):
            self.take()
            return self.unary()
        return self.postfix()

    def postfix(self) -> str:
        value = self.primary()
        while self.is_op(Token.OP_POST, {"%"}):
            self.take()
            value = f"({value}/100.0)"
        return value

    def primary(self) -> str:
        tok = self.take()
        if tok is None:
            raise Unsupported("unexpected end of formula")
        if tok.type == Token.OPERAND:
            return self.operand(tok)
        if tok.type == Token.PAREN and tok.subtype == Token.OPEN:
            inner = self.expr()
            close = self.take()
            if close is None or close.type != Token.PAREN:
                raise Unsupported("unbalanced parentheses")
            return f"({inner})"
        if tok.type == Token.FUNC and tok.subtype == Token.OPEN:
            return self.call(tok.value[:-1].upper())
        raise Unsupported(f"unexpected token {tok.value!r}")

    def operand(self, tok) -> str:
        if tok.subtype == Token.NUMBER:
            return repr(float(tok.value))
        if tok.subtype == Token.TEXT:
            return repr(tok.value[1:-1].replace('""', '"'))
        if tok.subtype == Token.LOGICAL:
            return "True" if tok.value.upper() == "TRUE" else "False"
        if tok.subtype == Token.ERROR:
            return f"_err({tok.value!r})"
        ref = parse_reference(tok.value, self.sheet, self.names)
        if ref.kind == "external":
            return f"_ext({ref.target!r})"
        if len(ref.cells) == 1 and ref.kind in ("cell", "name"):
            return f"_v({ref.cells[0]!r})"
        if ref.cells:
            return "[" + ",".join(f"_v({c!r})" for c in ref.cells) + "]"
        raise Unsupported(f"reference {tok.value}")

    def call(self, name: str) -> str:
        args: list[str] = []
        if self.peek() is not None and self.peek().type == Token.FUNC and self.peek().subtype == Token.CLOSE:
            self.take()
        else:
            while True:
                args.append(self.expr())
                tok = self.take()
                if tok is None:
                    raise Unsupported("unbalanced function call")
                if tok.type == Token.FUNC and tok.subtype == Token.CLOSE:
                    break
                if tok.type != Token.SEP:
                    raise Unsupported(f"unexpected {tok.value!r} in {name}()")
        if name == "IF":
            branches = [f"lambda: {a}" for a in args[1:]] or ["lambda: False"]
            return f"_if({args[0]},{','.join(branches)})"
        if name == "IFERROR":
            return f"_iferror({','.join(f'lambda: {a}' for a in args)})"
        if name not in FUNCTIONS:
            raise Unsupported(f"function {name}")
        return f"_f({name!r},{','.join(args)})"


def compile_formula(formula: str, own_sheet: str, names: dict[str, str] | None = None) -> str:
    try:
        tokens = [t for t in Tokenizer(formula).items if t.type != Token.WSPACE]
    except Exception as exc:
        raise Unsupported(f"tokenize: {exc}") from exc
    c = _Compiler(tokens, own_sheet, names)
    expr = c.expr()
    if c.peek() is not None:
        raise Unsupported(f"unexpected {c.peek().value!r}")
    return expr


def _if(cond, then, otherwise=lambda: False):
    return then() if cond else otherwise()


def _iferror(value, fallback):
    try:
        return value()
    except (ExcelError, ZeroDivisionError, TypeError, ValueError):
        return fallback()


def _ext(target: str):
    raise ExcelError(f"#REF! (external link {target})")


def _err(code: str):
    raise ExcelError(code)


def evaluate(expr: str, lookup: Callable[[str], Any]) -> Any:
    env = {
        "_v": lookup,
        "_f": lambda name, *a: FUNCTIONS[name](*a),
        "_if": _if,
        "_iferror": _iferror,
        "_ext": _ext,
        "_err": _err,
    }
    try:
        # helpers go in globals so the lambdas built for IF/IFERROR can see them
        return eval(expr, {"__builtins__": {}, **env})  # noqa: S307 - expression is built from formula tokens only
    except ZeroDivisionError as exc:
        raise ExcelError("#DIV/0!") from exc
