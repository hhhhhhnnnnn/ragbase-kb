"""计算器工具：ast 白名单安全求值（永不 eval 不可信字符串）。"""
import ast
import operator

from langchain_core.tools import tool

_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub,
           ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.Pow: operator.pow, ast.Mod: operator.mod}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_node(node):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value                                   # ① 数字常量
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        return _BINOPS[type(node.op)](_eval_node(node.left),   # ② 四则/幂/模
                                      _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval_node(node.operand))  # ③ 正负号
    raise ValueError(f"不支持的表达式元素: {type(node).__name__}")


@tool
def calculator(expression: str) -> str:
    """计算纯算术表达式并返回结果。expression 只支持数字与 + - * / ( ) ** % 运算，
    例如 "(2+3)*4"。不支持变量、函数调用或其他语法。"""
    try:
        result = _eval_node(ast.parse(expression, mode="eval"))
        return f"{expression} = {result}"
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError) as exc:
        return f"计算失败: {exc}"
