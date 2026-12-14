"""M10b-2 持久化 checkpointer：lifespan 安装 AsyncSqliteSaver、无 lifespan 回落 InMemory、
删除会话清理走 adelete_thread。

跨 loop 纪律：aiosqlite 连接绑定创建时的事件循环——对生产 saver 的协程断言一律放在
with TestClient 块内（同一循环），测试进程里用 asyncio.run 直连生产 saver 会跨 loop 报错。
"""
import asyncio

from fastapi.testclient import TestClient

from app.agent.graph import get_checkpointer
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import Conversation
from app.main import create_app
from app.security import Principal, get_current_user
from tests.fakes import FakeChat


def _client_with_chat(session):
    """lifespan 生效的客户端：会话/LLM 打桩（FakeChat 无工具脚本 → 纯文本直答）。"""
    from app.api.deps import get_llm

    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="api-token", is_admin=True)
    app.dependency_overrides[get_llm] = lambda: FakeChat(tokens=["回答"])
    return TestClient(app)


def test_lifespan_installs_async_sqlite_saver(session, settings):
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    with _client_with_chat(session) as client:
        assert client.get("/health").status_code == 200  # lifespan 已运行
        ckpt = get_checkpointer()
        assert isinstance(ckpt, AsyncSqliteSaver)   # 未安装 → 回落 InMemorySaver，此断言红
        assert (settings.data_dir / "checkpoints.db").exists()


def test_fallback_in_memory_without_lifespan(session, settings):
    # 不经 TestClient（无 lifespan）→ tmp 键未安装 → 兜底 InMemorySaver（既有测试的隔离语义）
    from langgraph.checkpoint.memory import MemorySaver

    assert isinstance(get_checkpointer(), MemorySaver)


def test_try_delete_thread_uses_adelete_thread(session, settings, monkeypatch):
    # _try_delete_thread 必须 await adelete_thread(str(cid))——sync delete_thread 对
    # AsyncSqliteSaver 不可用（M10b-2 契约）
    from app.services import conversation_service as cs

    calls: list[str] = []

    class _Stub:
        async def adelete_thread(self, thread_id: str) -> None:
            calls.append(thread_id)

    monkeypatch.setattr("app.agent.graph.get_checkpointer", lambda: _Stub())
    asyncio.run(cs._try_delete_thread(42))
    assert calls == ["42"]


def test_delete_conversation_endpoint_awaits_and_cleans_rows(session, settings):
    # 端点必须 await 服务层：漏 await 时 coroutine 不执行 → 行不删但返回 ok（静默失效）
    u_conv = Conversation(title="待删", user_id=0)
    session.add(u_conv)
    session.commit()
    cid = u_conv.id

    with _client_with_chat(session) as client:
        r = client.delete(f"/api/v1/conversations/{cid}")
        assert r.status_code == 200 and r.json() == {"ok": True}
        assert session.get(Conversation, cid) is None  # 行已删（漏 await → 仍存在 → 红）
        assert client.get(f"/api/v1/conversations/{cid}/messages").status_code == 404
