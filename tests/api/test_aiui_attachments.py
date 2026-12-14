"""AIUI 聊天附件契约测试（P1 Task 5：上传 /api/chat/attachments + 注入 + 历史恢复）。"""
import asyncio
import io
import json
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.aiui.ui_routes import aiui_router
from app.core.config import get_settings
from app.db.base import get_session


@pytest.fixture()
def att_env(session, settings, monkeypatch):
    from app.security import Principal, get_current_user

    s = get_settings()
    app = FastAPI()
    app.include_router(aiui_router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: Principal(id=0, username="aiui", is_admin=True)
    client = TestClient(app)
    yield {"client": client, "session": session}
    client.close()


def _upload(client, name="a.txt", data=None, ctype="text/plain"):
    if data is None:
        data = "部署步骤：1) 安装 2) 启动".encode("utf-8")
    return client.post("/api/chat/attachments",
                       files={"file": (name, io.BytesIO(data), ctype)},
                       data={"session_id": "att-s1"})


def test_upload_roundtrip(att_env):
    data = "部署步骤：1) 安装 2) 启动".encode("utf-8")
    r = _upload(att_env["client"], data=data)
    assert r.status_code == 200
    body = r.json()
    assert body["attachment_id"] and body["filename"] == "a.txt"
    assert body["content_type"] == "text/plain" and body["size"] == len(data)
    from app.aiui.attachments import attach_path

    assert attach_path(body["attachment_id"], "a.txt").is_file()


def test_upload_too_large(att_env, monkeypatch):
    monkeypatch.setattr(get_settings(), "attachment_max_mb", 1, raising=False)
    big = b"0" * (1024 * 1024 + 1)
    assert _upload(att_env["client"], data=big).status_code == 413


def test_apply_injects_and_truncates(att_env, monkeypatch):
    from app.aiui import attachments

    r = _upload(att_env["client"], data=b"A" * 200)
    aid = r.json()["attachment_id"]
    monkeypatch.setattr(get_settings(), "attachment_max_chars", 50, raising=False)
    query, meta = attachments.apply(att_env["session"], [aid], "帮我看这份文件")
    assert "[附件1: a.txt]" in query and "A" in query
    assert "已截断" in query
    assert "---附件内容结束---" in query and query.endswith("帮我看这份文件")
    assert meta and meta[0]["attachment_id"] == aid


def test_apply_image_placeholder(att_env):
    from app.aiui import attachments

    r = _upload(att_env["client"], name="p.png", data=b"\x89PNG", ctype="image/png")
    aid = r.json()["attachment_id"]
    query, meta = attachments.apply(att_env["session"], [aid], "这是什么")
    assert "图片暂不支持识别" in query
    assert meta[0]["name"] == "p.png"


def test_history_restores_attachments(att_env, session):
    from app.db.models import Message
    from app.services.conversation_service import create_conversation

    r = _upload(att_env["client"], name="doc.md", data="# 标题\n正文".encode("utf-8"),
                ctype="text/markdown")
    aid = r.json()["attachment_id"]
    conv = create_conversation(session, None, "附件会话", user_id=0)
    session.add(Message(conversation_id=conv.id, role="user", content="q",
                        attachments_json=[{"attachment_id": aid, "name": "doc.md",
                                           "content_type": "text/markdown"}]))
    session.commit()
    hist = att_env["client"].get(f"/api/chat/history/{conv.id}")
    m0 = hist.json()["messages"][0]
    assert m0["attachments"] == [{"id": aid, "name": "doc.md",
                                  "content_type": "text/markdown"}]


def test_run_backfills_user_row_attachments(att_env, session, monkeypatch):
    """网关路径：chat() 落 user 行后，网关回填 attachments_json（纯增量，不动 chat.py）。"""
    from types import SimpleNamespace

    from app.aiui.gateway import RunIn
    import app.aiui.gateway as g
    from app.db.models import Message
    from app.services.conversation_service import create_conversation

    holder = {"frames": [{"event": "done", "data": json.dumps({"message_id": 1})}]}
    monkeypatch.setattr(g, "_chat_response",
                        lambda **kw: SimpleNamespace(body_iterator=_agen(holder["frames"])))
    monkeypatch.setattr(g, "_deps", lambda session, user=None: {"user": user})

    r = _upload(att_env["client"], name="b.txt", data="附件正文XYZ".encode("utf-8"),
                ctype="text/plain")
    aid = r.json()["attachment_id"]
    conv = create_conversation(session, None, "回填会话", user_id=0)
    session.add(Message(conversation_id=conv.id, role="user", content="占位"))
    session.commit()

    payload = RunIn(message="帮我看附件", session_id=str(conv.id), agent=None,
                    attachment_ids=[aid])
    frames = asyncio.run(_drain(g.run_stream(payload, session)))
    last = json.loads(frames[-1]["data"])  # run_stream 输出 SSE 帧壳 {event, data}
    assert last["type"] == "run_completed"
    row = session.query(Message).filter_by(conversation_id=conv.id, role="user") \
        .order_by(Message.id.desc()).first()
    assert row.attachments_json and row.attachments_json[0]["attachment_id"] == aid


async def _drain(gen):
    return [f async for f in gen]


def _agen(frames):
    async def gen():
        for f in frames:
            yield f
    return gen()
