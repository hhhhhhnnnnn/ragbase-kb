"""M5 Task 2 测试：LoopRunner 桥接 + JSON Schema 适配 + MCP 工具包装（不依赖网络）。"""
import asyncio

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent, Tool
from pydantic import ValidationError

from app.db.models import MCPConnection
from app.mcp import client as mcp_client
from app.mcp.adapter import jsonschema_to_model, sanitize_server_name
from app.mcp.client import open_bundle
from app.mcp.runner import LoopRunner


class _FakeScalars:
    def __init__(self, items):
        self._items = items

    def __iter__(self):
        return iter(self._items)

    def all(self):
        return self._items


class _FakeDB:
    """open_bundle 的最小 DB 替身：scalars(...) 直接给行。"""

    def __init__(self, items):
        self._items = items

    def scalars(self, *args, **kwargs):
        return _FakeScalars(self._items)


def _conn(**overrides):
    base = dict(id=1, server_name="demo", transport="stdio", command="npx",
                args_json=[], env_json=None, url=None, headers_json=None,
                cwd=None, timeout=30, enabled=True, description="")
    base.update(overrides)
    return MCPConnection(**base)


class _FakeSession:
    def __init__(self, tools=()):
        self._tools = list(tools)

    async def list_tools(self):
        return type("R", (), {"tools": self._tools})()

    async def call_tool(self, name, args):
        return type("R", (), {"content": [TextContent(type="text", text="ok")]})()


def _tool(name, schema=None):
    return Tool(name=name, description="d", inputSchema=schema or {})


def test_runner_runs_coroutines_from_foreign_thread():
    async def add(a, b):
        await asyncio.sleep(0.01)
        return a + b

    with LoopRunner() as r:
        assert r.run(add(1, 2)) == 3          # RF#1：非 loop 线程投递协程
    coro = add(1, 2)
    with pytest.raises(RuntimeError, match="closed"):
        r.run(coro)                           # close 后拒绝
    coro.close()                              # 消除 never-awaited 警告


def test_jsonschema_types_and_required():
    model = jsonschema_to_model("echo", {
        "type": "object",
        "properties": {"text": {"type": "string"}, "count": {"type": "integer"},
                       "ratio": {"type": "number"}, "flag": {"type": "boolean"},
                       "tags": {"type": "array"}, "meta": {"type": "object"}},
        "required": ["text"],
    })
    inst = model(text="hi")                   # 可选字段缺省合法
    assert inst.text == "hi" and inst.count is None and inst.meta is None
    with pytest.raises(ValidationError):
        model(count=1)                        # 缺必填 text


def test_jsonschema_edge_shapes():
    assert jsonschema_to_model("noargs", {}).model_validate({}) is not None   # 空模型
    assert jsonschema_to_model("none", None).model_validate({}) is not None   # None schema
    weird = jsonschema_to_model("weird", {"properties": {"x": {"type": "alien"}}})
    assert weird(x="s").x == "s"              # 未知 type → str 兜底（RF#4）


def test_sanitize_server_name():
    assert sanitize_server_name("demo-1", 2) == "demo-1"
    assert sanitize_server_name("文件 服务", 7) == "_____"   # 非法字符逐一替换
    assert sanitize_server_name("###", 9) == "___"           # 全可替换字符 → 全下划线


def test_existing_names_collision_skipped(monkeypatch):
    async def fake_open(st, ctx):
        return _FakeSession([_tool("calculator"), _tool("weather")])

    monkeypatch.setattr(mcp_client, "_open_session", fake_open)
    bundle = open_bundle(_FakeDB([_conn(id=1, server_name="demo")]),
                         LoopRunner(),
                         existing_names={"mcp_demo_calculator"},   # 与内置撞名
                         transport_factories={"stdio": lambda params: None})
    assert [t.name for t in bundle.tools] == ["mcp_demo_weather"]  # 撞名的没进（RF#3）
    assert len(bundle.warnings) == 1 and "重名" in bundle.warnings[0]["detail"]
    bundle.close()


def test_stdio_env_passthrough_verbatim(monkeypatch):
    captured = {}

    def fake_stdio(params):
        captured["params"] = params
        return None   # ctx 被 fake_open 忽略

    async def fake_open(st, ctx):
        return _FakeSession()

    monkeypatch.setattr(mcp_client, "_open_session", fake_open)
    conn = _conn(env_json={"A": "1", "B": "2"}, cwd="D:/w", args_json=["-y", "pkg"])
    bundle = open_bundle(_FakeDB([conn]), LoopRunner(),
                         transport_factories={"stdio": fake_stdio})
    p = captured["params"]
    assert p.env == {"A": "1", "B": "2"}          # env 逐键原样（设计 §7）
    assert p.args == ["-y", "pkg"]                # 参数列表不截断
    assert p.cwd == "D:/w"
    assert "PATH" not in (p.env or {})            # 没掺 os.environ
    bundle.close()


def test_broken_transport_produces_warning(monkeypatch):
    def broken(params):
        raise RuntimeError("子进程起不来")

    async def fake_open(st, ctx):
        return _FakeSession([_tool("echo")])

    monkeypatch.setattr(mcp_client, "_open_session", fake_open)
    conn_a = _conn(id=1, server_name="bad", transport="stdio")
    conn_b = _conn(id=2, server_name="good", transport="sse", url="http://a/sse")
    bundle = open_bundle(_FakeDB([conn_a, conn_b]), LoopRunner(),
                         transport_factories={"stdio": broken,
                                              "sse": lambda url, headers: None})
    assert bundle.tools and bundle.tools[0].name == "mcp_good_echo"   # 好的照常（RF#2）
    assert len(bundle.warnings) == 1
    assert bundle.warnings[0]["server"] == "bad"
    assert "子进程起不来" in bundle.warnings[0]["detail"]
    bundle.close()


def test_in_memory_echo_tool_invokes(monkeypatch):
    """真协议回环：FastMCP in-memory server + LoopRunner 全桥接。"""
    server = FastMCP("t")

    @server.tool()
    def echo(text: str) -> str:
        return f"echo: {text}"

    def memory_factory(_url, _headers):
        # 该 helper 直出已 initialize 的 ClientSession（不经 read/write 建会话）
        return create_connected_server_and_client_session(server)

    async def fake_open(st, ctx):
        return await st.enter_async_context(ctx)

    monkeypatch.setattr(mcp_client, "_open_session", fake_open)
    conn = _conn(server_name="demo", transport="memory", url="ignored")
    with LoopRunner() as runner:
        bundle = open_bundle(_FakeDB([conn]), runner,
                             transport_factories={"memory": memory_factory})
        assert bundle.warnings == []
        (tool,) = bundle.tools
        assert tool.name == "mcp_demo_echo"
        assert tool.invoke({"text": "hi"}) == "echo: hi"
        bundle.close()


# ── P4（p4-agents 计划 Task 5）：conn_ids 连接子集 ──────────────────────────

def test_open_bundle_conn_ids_filter(session, monkeypatch):
    """conn_ids：None=全量现状；set=仅勾选（悬空 id 自然不命中）；空集=零连接空 bundle。"""
    from app.security import Principal  # noqa: F401  (session fixture 依赖链)

    async def fake_open(st, ctx):
        return _FakeSession([_tool("echo")])

    monkeypatch.setattr(mcp_client, "_open_session", fake_open)
    session.add_all([
        _conn(id=1, server_name="one", transport="sse", url="http://1/sse"),
        _conn(id=2, server_name="two", transport="sse", url="http://2/sse"),
        _conn(id=3, server_name="three", transport="sse", url="http://3/sse"),
    ])
    session.commit()

    def mk(ids):
        return open_bundle(session, LoopRunner(),
                           transport_factories={"sse": lambda url, headers: None},
                           conn_ids=ids)

    b1 = mk({1})
    assert {t.name for t in b1.tools} == {"mcp_one_echo"}
    b1.close()
    b2 = mk(None)
    assert {t.name for t in b2.tools} == {"mcp_one_echo", "mcp_two_echo", "mcp_three_echo"}
    b2.close()
    b3 = mk(set())
    assert b3.tools == [] and b3.warnings == [], "空集 = 明确不挂任何 MCP"
    b3.close()
    b4 = mk({2, 999})
    assert {t.name for t in b4.tools} == {"mcp_two_echo"}, "悬空 id 自然不命中"
    b4.close()
