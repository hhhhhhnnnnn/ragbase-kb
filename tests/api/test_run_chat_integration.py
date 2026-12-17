"""run-ledger Task 3 集成测试：chat() 的 run 登记（v1 直连兜底）、usage 采集、step 帧开关。

- 状态迁移唯一写者 = _gen（账本裁定）：completed/failed/cancelled/waiting 均由其驱动
- usage 来自 on_chat_model_end 的 usage_metadata（FakeChat 子类逐 chunk 注入，合并语义实测）
- with_steps=False（v1 直连默认）帧序列与基线逐帧一致——契约零破坏回归钉
"""
import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.api.deps import get_llm
from app.db.base import get_session
from app.db.models import Conversation, Run, User
from app.main import create_app
from app.security import hash_password
from tests.fakes import FakeChat, FakeEmbedder

USAGE = {"input_tokens": 11, "output_tokens": 7, "total_tokens": 18}


class UsageFakeChat(FakeChat):
    """每个输出块带 usage_metadata；只挂在首块上——合并语义（求和/取非空）下合并结果均 = 11/7。"""

    usage: dict = USAGE

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        first = True
        for gen in super()._stream(messages, stop=stop, run_manager=run_manager, **kwargs):
            c = gen.message
            yield ChatGenerationChunk(message=AIMessageChunk(
                content=c.content,
                tool_call_chunks=list(c.tool_call_chunks or []),
                usage_metadata=self.usage if first else None,
            ))
            first = False


@pytest.fixture()
def sse_client(session):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_llm] = lambda: FakeChat(tokens=["知识库", "回答"])
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def usage_client(session):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_llm] = lambda: UsageFakeChat(tokens=["知识库", "回答"])
    with TestClient(app) as c:
        yield c


def _user(session, name, *, admin=True):
    u = User(username=name, password_hash=hash_password(f"pw-{name}"), is_admin=admin)
    session.add(u)
    session.commit()
    return u


def _conv(session, user_id):
    conv = Conversation(title="c", user_id=user_id)  # 不绑 KB → rag no_hit 路径
    session.add(conv)
    session.commit()
    return conv


def _login(client, name, pw):
    r = client.post("/api/v1/auth/login", json={"username": name, "password": pw})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _collect_sse(client, headers, payload):
    with client.stream("POST", "/api/v1/chat", headers=headers, json=payload) as resp:
        assert resp.status_code == 200
        events: list = []
        for line in resp.iter_lines():
            if line.startswith("event:"):
                events.append([line.split(":", 1)[1].strip(), None])
            elif line.startswith("data:") and events:
                events[-1][1] = json.loads(line.split(":", 1)[1].strip())
    return [(name, data) for name, data in events]


def test_usage_recorded_on_completed(usage_client, session):
    u = _user(session, "alice")
    conv = _conv(session, u.id)
    headers = _login(usage_client, "alice", "pw-alice")
    events = _collect_sse(usage_client, headers,
                          {"conversation_id": conv.id, "query": "问题", "mode": "rag"})
    assert [n for n, _ in events] == ["no_hit", "delta", "delta", "done"]
    row = session.query(Run).one()
    assert row.conversation_id == conv.id
    assert row.status == "completed" and row.end_time is not None
    assert row.tokens_in == 11 and row.tokens_out == 7
    assert row.llm_calls == 1 and row.tool_calls == 0


def test_missing_usage_is_zero_not_crash(sse_client, session):
    u = _user(session, "bob")
    conv = _conv(session, u.id)
    headers = _login(sse_client, "bob", "pw-bob")
    events = _collect_sse(sse_client, headers,
                          {"conversation_id": conv.id, "query": "问题", "mode": "rag"})
    assert [n for n, _ in events] == ["no_hit", "delta", "delta", "done"]
    row = session.query(Run).one()
    assert row.status == "completed" and row.end_time is not None
    assert row.tokens_in == 0 and row.tokens_out == 0 and row.llm_calls == 1


def test_v1_direct_mints_run_row(sse_client, session):
    u = _user(session, "carol")
    conv = _conv(session, u.id)
    headers = _login(sse_client, "carol", "pw-carol")
    _collect_sse(sse_client, headers,
                 {"conversation_id": conv.id, "query": "问题", "mode": "rag"})
    row = session.query(Run).one()
    assert len(row.id) == 32  # uuid hex，wire run_id 同源形状
    assert row.session_id is None  # v1 直连无 aiui 会话标识
    assert row.agent_name == "通用智能体"  # None 归一
    assert row.mode == "rag"


def test_steps_opt_in_frames(sse_client, session):
    u = _user(session, "dave")
    conv = _conv(session, u.id)
    headers = _login(sse_client, "dave", "pw-dave")
    # 默认（v1 契约）：无任何 step 帧，帧序列与基线逐帧一致
    events = _collect_sse(sse_client, headers,
                          {"conversation_id": conv.id, "query": "问题", "mode": "rag"})
    assert [n for n, _ in events] == ["no_hit", "delta", "delta", "done"]

    # opt-in：step_start/step_end 与图节点一一配对；refs/no_hit 在节点体内发出 →
    # 位于该节点 start 与 end 之间（实测裁定，见账本 Task 3 Ruling #4）
    events2 = _collect_sse(sse_client, headers,
                           {"conversation_id": conv.id, "query": "问题", "mode": "rag",
                            "with_steps": True})
    names = [n for n, _ in events2]
    assert names == ["step_start", "no_hit", "step_end", "step_start",
                     "delta", "delta", "step_end", "done"]
    starts = [d for n, d in events2 if n == "step_start"]
    assert [s["name"] for s in starts] == ["retrieve", "agent"]
    assert [s["kind"] for s in starts] == ["tool", "reasoning"]
    assert [s["label"] for s in starts] == ["检索知识库", "生成回答"]
    assert all(isinstance(s["start"], int) for s in starts)
    ends = {d["step_id"]: d for n, d in events2 if n == "step_end"}
    assert set(ends) == {s["step_id"] for s in starts}
    assert all(d["status"] == "done" and isinstance(d["end"], int) for d in ends.values())


def test_build_failure_marks_run_failed(session, monkeypatch):
    """构建阶段（建图/装配）抛错时 run 行必须落 failed——否则行永挂 running（评审 Important 1）。"""
    import app.api.chat as chat_mod
    from app.api.chat import chat as chat_fn
    from app.api.schemas import ChatIn
    from app.security import Principal

    conv = Conversation(title="c4", user_id=0)
    session.add(conv)
    session.commit()

    def boom(*a, **kw):
        raise RuntimeError("graph build down")

    monkeypatch.setattr(chat_mod, "build_rag_graph", boom)
    with pytest.raises(RuntimeError):
        chat_fn(body=ChatIn(conversation_id=conv.id, query="q", mode="rag"),
                user=Principal(id=0, username="api-token", is_admin=True),
                session=session, embedder=FakeEmbedder(),
                store_factory=lambda key: None, llm=FakeChat(tokens=["x"]))
    row = session.query(Run).one()
    assert row.status == "failed" and row.end_time is not None
    assert "graph build down" in (row.error or "")
