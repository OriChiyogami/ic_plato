"""规则阵列：按 i 表达式批量生成器件参数。

表达式只允许四则运算、乘方、括号、变量 i 和少量数学函数；
数字可带 SPICE 单位后缀（1u、30n、2p、1k、1meg），也支持 "(1+i)um" 这种写法。
"""
from __future__ import annotations

import ast
import math
import re
from typing import Any

from .units import format_value

_UNITS = {
    "t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3,
    "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18,
    "mil": 25.4e-6,
}
_UNIT_ALT = "|".join(sorted(_UNITS, key=len, reverse=True))

_NUM_UNIT = re.compile(
    rf"(?<![\w.])(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*({_UNIT_ALT})(?:[a-zA-Z]*)",
    re.IGNORECASE,
)
_CLOSE_UNIT = re.compile(rf"\)\s*({_UNIT_ALT})(?:[a-zA-Z]*)", re.IGNORECASE)
_FUNCS = {
    "abs": abs, "min": min, "max": max, "sqrt": math.sqrt,
    "floor": math.floor, "ceil": math.ceil, "round": round,
    "pow": pow,
}
_INT_PARAMS = {"m", "nf"}


class ArrayExprError(ValueError):
    pass


def _translate(expr: str) -> str:
    text = str(expr).strip()
    if not text:
        raise ArrayExprError("表达式为空")

    def num_repl(m: re.Match[str]) -> str:
        value = float(m.group(1)) * _UNITS[m.group(2).lower()]
        return repr(value)

    def close_repl(m: re.Match[str]) -> str:
        return ") * " + repr(_UNITS[m.group(1).lower()])

    text = _CLOSE_UNIT.sub(close_repl, text)
    text = _NUM_UNIT.sub(num_repl, text)
    return text


def _validate(tree: ast.AST) -> None:
    allowed = (
        ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name,
        ast.Load, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod,
        ast.USub, ast.UAdd, ast.Call, ast.Tuple,
    )
    for node in ast.walk(tree):
        if not isinstance(node, allowed):
            raise ArrayExprError(f"表达式里不允许 {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id not in ("i", *_FUNCS):
            raise ArrayExprError(f"未知变量 {node.id}（只允许 i）")
        if isinstance(node, ast.Call) and not isinstance(node.func, ast.Name):
            raise ArrayExprError("只允许调用内置数学函数")
        if isinstance(node, ast.Call) and node.func.id not in _FUNCS:
            raise ArrayExprError(f"未知函数 {node.func.id}")


def evaluate(expr: str, i: int) -> float:
    """求值第 i 个成员的表达式；i 从 0 开始。"""
    try:
        tree = ast.parse(_translate(expr), mode="eval")
    except SyntaxError as e:
        raise ArrayExprError(f"表达式语法错误: {expr}") from e
    _validate(tree)
    try:
        value = eval(compile(tree, "<array>", "eval"), {"__builtins__": {}},
                     {"i": float(i), **_FUNCS})
    except Exception as e:  # noqa: BLE001
        raise ArrayExprError(f"表达式 {expr} 求值失败: {e}") from None
    if isinstance(value, complex) or not math.isfinite(float(value)):
        raise ArrayExprError(f"表达式 {expr} 结果不是有限实数")
    return float(value)


def format_param(param: str, value: float) -> str:
    low = param.lower()
    if low in _INT_PARAMS:
        rounded = int(round(value))
        if abs(value - rounded) > 1e-9:
            raise ArrayExprError(f"{param} 必须是整数（当前 {value:g}）")
        return str(rounded)
    return format_value(value)


def evaluate_params(exprs: dict[str, str], i: int) -> dict[str, str]:
    return {k: format_param(k, evaluate(v, i)) for k, v in exprs.items()}


def member_name(pattern: str, base_name: str, index: int) -> str:
    text = str(pattern or "{base}_{i}")
    try:
        name = text.format(base=base_name, i=index)
    except (KeyError, IndexError, ValueError) as e:
        raise ArrayExprError(f"命名模板不合法: {pattern}") from e
    name = name.strip().replace(" ", "_")
    if not name or not name[0].isalpha():
        raise ArrayExprError(f"生成的器件名 {name!r} 必须以字母开头")
    return name


def rule_payload(rule: Any) -> dict[str, Any]:
    if hasattr(rule, "model_dump"):
        return rule.model_dump(mode="json")
    return dict(rule or {})
