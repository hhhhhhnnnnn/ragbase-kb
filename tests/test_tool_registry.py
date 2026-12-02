from datetime import datetime

import pytest

from app.agent.tool_registry import ToolRegistry, tool_registry
from app.agent.tools import register_builtin_tools
from app.agent.tools.calculator_tool import calculator
from app.agent.tools.time_tool import get_current_time


def test_register_and_get():
    reg = ToolRegistry()
    assert reg.register(get_current_time) is get_current_time
    assert reg.get("get_current_time") is get_current_time
    assert reg.get("nope") is None
    assert reg.names() == ["get_current_time"]
    assert reg.all() == [get_current_time]


def test_duplicate_name_raises():
    reg = ToolRegistry()
    reg.register(get_current_time)
    with pytest.raises(ValueError, match="重名"):
        reg.register(get_current_time)


def test_builtin_registration_into_singleton():
    register_builtin_tools(tool_registry)
    names = set(tool_registry.names())
    assert {"get_current_time", "calculator", "web_search"} <= names
    # 注册对象必须是 @tool 包装（有 name/description/args_schema，供 bind_tools 用）
    assert hasattr(tool_registry.get("web_search"), "args_schema")


def test_calculator_basic_arithmetic():
    assert calculator.invoke({"expression": "(2+3)*4"}) == "(2+3)*4 = 20"
    assert calculator.invoke({"expression": "2**10"}) == "2**10 = 1024"
    assert calculator.invoke({"expression": "-5 + 3"}) == "-5 + 3 = -2"


def test_calculator_division_by_zero_returns_text():
    out = calculator.invoke({"expression": "1/0"})
    assert "计算失败" in out


def test_calculator_rejects_import_injection():
    # ast 白名单：Call/Attribute 节点被拒，无副作用
    out = calculator.invoke({"expression": "__import__('os').system('echo pwned')"})
    assert "计算失败" in out
    assert "pwned" not in out


def test_time_tool_format_contract():
    out = get_current_time.invoke({})
    assert datetime.strptime(out, "%Y-%m-%d %H:%M:%S")  # 合同格式可解析
