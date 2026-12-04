"""MCP 工具适配：命名清理、inputSchema→pydantic、包装为 StructuredTool。

依赖方向：client → adapter 单向；call_tool 放本模块（只依赖 session 与 mcp.types），
避免 client↔adapter 循环 import。
"""
import re

from langchain_core.tools import StructuredTool
from mcp.types import TextContent
from pydantic import BaseModel, create_model

_TYPE_MAP = {"string": str, "integer": int, "number": float,
             "boolean": bool, "array": list, "object": dict}


def sanitize_server_name(name: str, fallback_id: int) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", name or "")
    return cleaned or f"server{fallback_id}"     # 全是怪字符 → server{id}


def jsonschema_to_model(tool_name: str, schema: dict | None) -> type[BaseModel]:
    """MCP inputSchema → pydantic 模型（bind_tools 的 args_schema）。

    未知/缺失 type → str 兜底；required → 必填(...)，其余默认 None；
    无 properties → 空模型（无参工具）。
    """
    schema = schema or {}
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    safe = re.sub(r"\W", "_", tool_name)         # create_model 名必须是合法标识符
    fields = {}
    for pname, pspec in props.items():
        ptype = _TYPE_MAP.get(pspec.get("type"), str)
        fields[pname] = (ptype, ...) if pname in required else (ptype | None, None)
    return create_model(f"{safe}_args", **fields)


async def call_tool(session, name: str, args: dict) -> str:
    """调用 MCP 工具并拼接文本结果（async）——同步侧经 runner.run 驱动。"""
    result = await session.call_tool(name, args)
    return "\n".join(c.text for c in result.content
                     if isinstance(c, TextContent))


def wrap_tool(server_name, server_id, mcp_tool, session, runner, full_name) -> StructuredTool:
    """包装 MCP 工具为同步 StructuredTool；执行经 runner 桥到 loop 线程。"""
    model = jsonschema_to_model(full_name, mcp_tool.inputSchema)

    def _invoke(**kwargs) -> str:
        # 可选参数填 None ≠ 合法 null：JSON Schema 语义是「不传」，过滤后再调 MCP
        clean = {k: v for k, v in kwargs.items() if v is not None}
        return runner.run(call_tool(session, mcp_tool.name, clean))

    return StructuredTool.from_function(
        func=_invoke, name=full_name,
        description=mcp_tool.description or "",  # 空 description 也能注册
        args_schema=model)                       # 不传 schema 则参数全变 string
