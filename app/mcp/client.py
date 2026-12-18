"""MCP 连接层：三传输分发、请求级 McpBundle 生命周期、单 server 失败跳过。

关键约束：anyio 的 cancel scope 必须在**同一个 task** 内进出——所以每个 server
的连接/保持/收尾全部跑在一个长生命周期 task 里（_lifecycle），close 用事件唤醒它
自然退出，绝不能把 AsyncExitStack 的 enter/exit 拆到多个 run_coroutine_threadsafe
调用里（那会产生不同 task，收尾时 RuntimeError）。
"""
import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field

from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client
from sqlalchemy import select

from app.db.models import MCPConnection
from app.mcp import adapter
from app.mcp.runner import LoopRunner


@dataclass
class McpBundle:
    """请求级句柄：合流后的工具 + 警告 + 关闭动作（close 幂等）。"""
    tools: list
    warnings: list[dict] = field(default_factory=list)
    close: Callable[[], None] = lambda: None


async def _open_session(st: contextlib.AsyncExitStack, ctx) -> ClientSession:
    """async 侧：连接上下文入栈 + 建会话 + MCP 握手（只能跑在 loop 线程）。"""
    read, write, *_ = await st.enter_async_context(ctx)   # *_ 吃掉 streamablehttp 的三元组尾巴
    session = await st.enter_async_context(ClientSession(read, write))
    await session.initialize()
    return session


async def _wait_event(ev: asyncio.Event) -> None:
    await ev.wait()


def _start_connection(runner: LoopRunner, conn, factories: dict):
    """启动连接生命周期 task：返回 (session, fut, close_event)。

    失败（未知传输/连接/握手）抛异常；就绪后 session 可用，生命周期 task
    挂起在 close_event 上等待收尾信号。
    """
    factory = factories.get(conn.transport)
    if factory is None:
        raise ValueError(f"未知传输类型: {conn.transport}")

    if conn.transport == "stdio":
        ctx = factory(StdioServerParameters(
            command=conn.command,
            args=conn.args_json or [],   # list 原样，不截断（设计 §7）
            env=conn.env_json,           # 原样透传；None → SDK 默认安全环境，不掺 os.environ
            cwd=conn.cwd,
        ))
    else:                                # sse / streamable_http：签名统一是 (url, headers)
        ctx = factory(conn.url, conn.headers_json)

    ready = asyncio.Event()
    close_ev = asyncio.Event()
    out: dict = {}

    async def _lifecycle():
        """长生命周期 task：进入 → 挂起等 close 信号 → 同 task 内自然收尾。"""
        try:
            async with contextlib.AsyncExitStack() as st:
                out["session"] = await _open_session(st, ctx)
                ready.set()
                await close_ev.wait()
        finally:
            ready.set()                  # 失败路径也放行，同步侧不挂死

    fut = asyncio.run_coroutine_threadsafe(_lifecycle(), runner.loop)
    runner.run(_wait_event(ready))
    if "session" not in out:
        exc = fut.exception(timeout=5)   # 等 lifecycle 任务落地异常
        raise exc if exc is not None else RuntimeError("连接失败：未知原因")
    return out["session"], fut, close_ev


def open_bundle(db_session, runner: LoopRunner, existing_names: set[str] | None = None,
                transport_factories: dict | None = None,
                conn_ids: set[int] | None = None) -> McpBundle:
    """遍历 enabled MCPConnection，连接并包装全部工具为 McpBundle。

    单 server 失败（连接/列举/未知传输）→ warnings 累积并跳过，其余照常（设计 §10-8）。

    conn_ids（P4 连接子集，design「chat 接线」）：None = 现状全量 enabled 连接；
    set[int] = 仅勾选连接（悬空 id 自然不命中，优雅跳过）；空集 = 零连接（空 bundle，
    无工具无警告——agent 明确不挂任何 MCP）。"""
    factories = transport_factories or {"stdio": stdio_client, "sse": sse_client,
                                        "streamable_http": streamablehttp_client}
    runner.start()
    tools: list = []
    warnings: list[dict] = []
    seen = set(existing_names or ())
    lifecycles: list[tuple] = []         # (fut, close_ev)

    q = select(MCPConnection).where(MCPConnection.enabled == True)  # noqa: E712
    if conn_ids is not None:
        q = q.where(MCPConnection.id.in_(conn_ids))
    for conn in db_session.scalars(q):
        try:
            session, fut, close_ev = _start_connection(runner, conn, factories)
            lifecycles.append((fut, close_ev))
            for tc in runner.run(session.list_tools()).tools:
                name = f"mcp_{adapter.sanitize_server_name(conn.server_name, conn.id)}_{tc.name}"
                if name in seen:         # 重名 → 跳过不覆盖（RF#3）
                    warnings.append({"server": conn.server_name,
                                     "detail": f"工具重名跳过: {name}"})
                    continue
                seen.add(name)
                tools.append(adapter.wrap_tool(conn.server_name, conn.id,
                                               tc, session, runner, name))
        except Exception as exc:         # ← per-server try：坏一个不拖全部（RF#2）
            warnings.append({"server": conn.server_name, "detail": str(exc)[:200]})

    closed = False

    def _close():
        nonlocal closed
        if closed:
            return
        closed = True

        async def _signal(ev: asyncio.Event) -> None:
            ev.set()

        for fut, close_ev in lifecycles:
            asyncio.run_coroutine_threadsafe(_signal(close_ev), runner.loop)  # 唤醒生命周期 task
        for fut, _ in lifecycles:
            try:
                fut.result(timeout=runner.timeout)   # 同一 task 内 unwind（anyio 约束）
            except Exception:            # 收尾异常不影响 close 完成性
                pass
        runner.close()

    return McpBundle(tools=tools, warnings=warnings, close=_close)
