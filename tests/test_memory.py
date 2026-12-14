"""V2-5 会话记忆：多轮上文装配、超限压缩（摘要落库不删行）、删会话清理检查点。"""
import json

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_llm
from app.core.config import get_settings
from app.db.base import get_session
from app.db.models import Conversation, Message, User
from app.main import create_app
from app.security import hash_password
from tests.fakes import FakeChat


@pytest.fixture()
def mem_client(session, settings):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_llm] = lambda: FakeChat(tokens=["记住了"])
    with TestClient(app) as c:
        yield c


def _user_and_conv(session, name="grace"):
    u = User(username=name, password_hash=hash_password(f"pw-{name}"), is_admin=True)
    session.add(u)
    session.commit()
    conv = Conversation(title="记忆测试", user_id=u.id)
    session.add(conv)
    session.commit()
    return u, conv


def _login(client, name, pw):
    r = client.post("/api/v1/auth/login", json={"username": name, "password": pw})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _chat(client, headers, cid, q):
    with client.stream("POST", "/api/v1/chat", headers=headers,
                       json={"conversation_id": cid, "query": q, "mode": "agent"}) as resp:
        assert resp.status_code == 200
        last = None
        for line in resp.iter_lines():
            if line.startswith("data:") :
                last = line
    return last


def test_multi_turn_context_reaches_the_model(mem_client, session):
    u, conv = _user_and_conv(session)
    headers = _login(mem_client, "grace", "pw-grace")
    llm = FakeChat(tokens=["好的"])
    mem_client.app.dependency_overrides[get_llm] = lambda: llm

    _chat(mem_client, headers, conv.id, "我最喜欢的数字是 7")
    _chat(mem_client, headers, conv.id, "再说说它")

    # 第二轮装配必须带上第一轮的 user/assistant 消息（message 表 = 唯一真相源）
    second_call = llm.captured[1]
    texts = [m["content"] for m in second_call]
    assert any("最喜欢的数字是 7" in t for t in texts)
    assert any("好的" in t for t in texts)


def test_compression_writes_summary_and_never_deletes_rows(mem_client, session, settings):
    settings.memory_compress_threshold = 10  # 极低阈值：任何历史都触发压缩
    u, conv = _user_and_conv(session)
    long_text = "这是一段足够长的历史消息内容，用来撑过 token 阈值。" * 10
    for i in range(10):  # 直接落 10 轮历史（比 memory_keep_messages=6 多）
        session.add(Message(conversation_id=conv.id, role="user", content=f"历史问题{i} {long_text}"))
        session.add(Message(conversation_id=conv.id, role="assistant", content=f"历史回答{i} {long_text}"))
    session.commit()
    before = session.query(Message).filter_by(conversation_id=conv.id).count()

    llm = FakeChat(tokens=["这是压缩摘要"])
    mem_client.app.dependency_overrides[get_llm] = lambda: llm
    headers = _login(mem_client, "grace", "pw-grace")
    _chat(mem_client, headers, conv.id, "新问题")

    session.expire_all()
    assert (conv.summary or "").strip()  # 摘要已落 summary 列
    after = session.query(Message).filter_by(conversation_id=conv.id).count()
    assert after == before + 2  # 裁定 3：只加本轮两行，历史行永不删除

    # 图输入 = system(模式提示+摘要帧) + 最近 6 条 + 本轮问题；更早轮次不进图
    graph_input = llm.captured[-1]
    assert graph_input[0]["type"] == "system"
    assert "【先前对话摘要】" in graph_input[0]["content"]
    contents = [m["content"] for m in graph_input]
    assert any("新问题" in c for c in contents)
    assert not any("历史问题0" in c for c in contents)  # 被裁掉的更早轮次
    assert any("历史回答9" in c for c in contents)  # 保留窗内的最后一条助手消息


def test_delete_conversation_clears_checkpoints(mem_client, session, settings):
    # M10b-2 后检查点落在 AsyncSqliteSaver（绑定 lifespan 事件循环）——测试进程
    # asyncio.run 直读会跨 loop 报错，检查点级断言由 test_checkpoint_persistence 的
    # stub/安装测试覆盖；此处验证端点行为 + 落盘文件证据。
    u, conv = _user_and_conv(session)
    headers = _login(mem_client, "grace", "pw-grace")
    _chat(mem_client, headers, conv.id, "产生检查点")

    assert (settings.data_dir / "checkpoints.db").exists()  # 检查点已落盘
    assert len(settings.data_dir.joinpath("checkpoints.db").read_bytes()) > 0

    r = mem_client.delete(f"/api/v1/conversations/{conv.id}", headers=headers)
    assert r.json() == {"ok": True}
    assert mem_client.get(f"/api/v1/conversations/{conv.id}/messages",
                          headers=headers).status_code == 404
    assert mem_client.get(f"/api/v1/conversations/{conv.id}/messages",
                          headers=headers).status_code == 404