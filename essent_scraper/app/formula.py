"""Safe arithmetic for derived tariffs.

The mapping file can compute a value from extracted keys, e.g.::

    derived:
      energy_all_in_enkeltarief_stroom:
        entity: input_number.energy_all_in_enkeltarief_stroom
        formula: "stroom_enkelvoudig + eb_stroom + netbeheerkosten_stroom"

Only numbers, names, ``+ - * /``, parentheses and ``round/min/max/abs`` are
allowed. There is no attribute access, no indexing and no exponentiation.
"""

from __future__ import annotations

import ast
import math
from typing import Any, Mapping

__all__ = ["FormulaError", "evaluate", "namespace"]


class FormulaError(ValueError):
    pass


def _round(value: float, digits: float = 0) -> float:
    return round(value, int(digits))


_CALLS = {"round": _round, "min": min, "max": max, "abs": abs}

_BINOPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
}

_UNARYOPS = {
    ast.UAdd: lambda a: a,
    ast.USub: lambda a: -a,
}


def namespace(
    values: Mapping[str, dict[str, Any]],
    constants: Mapping[str, Any] | None = None,
) -> dict[str, float]:
    """Flat name -> number view of the extracted values.

    Constants come first so a freshly scraped value always wins over a
    hardcoded fallback.
    """
    space: dict[str, float] = {}
    for name, value in (constants or {}).items():
        try:
            space[str(name)] = float(value)
        except (TypeError, ValueError):
            continue
    for key, entry in values.items():
        if not isinstance(entry, dict):
            continue
        value = entry.get("value")
        if value is None:
            continue
        try:
            space[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    return space


def evaluate(formula: str, space: Mapping[str, float]) -> float:
    if not formula or not formula.strip():
        raise FormulaError("empty formula")

    try:
        tree = ast.parse(formula, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"invalid syntax: {exc.msg}") from exc

    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return walk(node.body)

        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise FormulaError("only numbers are allowed")
            return float(node.value)

        if isinstance(node, ast.Name):
            if node.id not in space:
                raise FormulaError(f"unknown value '{node.id}'")
            return float(space[node.id])

        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARYOPS:
            return float(_UNARYOPS[type(node.op)](walk(node.operand)))

        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            left = walk(node.left)
            right = walk(node.right)
            try:
                result = float(_BINOPS[type(node.op)](left, right))
            except ZeroDivisionError as exc:
                raise FormulaError("division by zero") from exc
            if not math.isfinite(result):
                raise FormulaError("result is not a finite number")
            return result

        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _CALLS:
                raise FormulaError("unsupported function")
            if node.keywords:
                raise FormulaError("keyword arguments are not supported")
            args = [walk(arg) for arg in node.args]
            return float(_CALLS[node.func.id](*args))

        raise FormulaError(f"unsupported expression: {type(node).__name__}")

    return float(walk(tree))
