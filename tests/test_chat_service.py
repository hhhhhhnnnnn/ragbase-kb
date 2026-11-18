from sqlalchemy import select

from app.db.models import Message
from app.services import chat_service as chat
from app.services import conversation_service as convs
from app.services import ingest_service as ing
from app.services import kb_service as kbs
from tests.fakes import FakeChat, FakeEmbedder, make_store

MD = "# 指南\n\n" + "知识库正文内容。" * 20


def _seed_conversation(session, settings):
    kb = kbs.create_kb(session, name="samples", description="d", embed_model="e")
    f = ing.create_file_record(session, "samples", "guide.md", MD.encode())
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)("samples"))
    conv = convs.create_conversation(session, "samples", "问答")
    return kb, conv


def test_stream_hit_event_sequence(session, settings):
    kb, conv = _seed_conversation(session, settings)
    fake = FakeChat(tokens=("答案", "如下"))
    events = list(chat.stream_chat(session, conv, "知识库正文内容是什么？",
                                   embedder=FakeEmbedder(),
                                   store_factory=make_store(settings),
                                   llm=fake))
    assert [e["type"] for e in events] == ["refs", "delta", "delta", "done"]
    refs_event = events[0]
    assert refs_event["refs"][0]["filename"] == "guide.md"
    assert events[-1]["message_id"] is not None
    msgs = session.execute(
        select(Message).where(Message.conversation_id == conv.id)).scalars().all()
    assert [m.role for m in msgs] == ["user", "assistant"]
    assistant = msgs[1]
    assert assistant.content == "答案如下"
    assert assistant.refs_json[0]["filename"] == "guide.md"
    # system prompt 引用块拼装正确
    system = fake.captured[0][0]
    assert system["role"] == "system"
    assert "[1]" in system["content"] and "知识库正文内容" in system["content"]


def test_stream_no_hit(session, settings):
    kb, conv = _seed_conversation(session, settings)
    fake = FakeChat(tokens=("通识", "回答"))
    events = list(chat.stream_chat(session, conv, "完全无关的查询文本",
                                   embedder=FakeEmbedder(),
                                   store_factory=make_store(settings),
                                   llm=fake, score_threshold=0.0))
    assert events[0]["type"] == "no_hit"
    assert all(e["type"] != "refs" for e in events)
    assert "未命中" in fake.captured[0][0]["content"]  # NO_HIT 提示词生效
    msgs = session.execute(
        select(Message).where(Message.conversation_id == conv.id)).scalars().all()
    assert msgs[1].refs_json == []


def test_llm_empty_stream_no_assistant_row(session, settings):
    # Review Focus #4：LLM 空流 → done.message_id None，不落 assistant 行
    kb, conv = _seed_conversation(session, settings)
    fake = FakeChat(tokens=[])
    events = list(chat.stream_chat(session, conv, "问题", embedder=FakeEmbedder(),
                                   store_factory=make_store(settings), llm=fake))
    assert events[-1] == {"type": "done", "message_id": None}
    msgs = session.execute(
        select(Message).where(Message.conversation_id == conv.id)).scalars().all()
    assert [m.role for m in msgs] == ["user"]


def test_llm_error_yields_error_and_saves_partial(session, settings):
    # 流中 LLM 失败：error 事件 + 已生成的部分回答照常落库（error/delta/done 并存）
    kb, conv = _seed_conversation(session, settings)
    fake = FakeChat(tokens=("部分", "回答"), error_after=1)
    events = list(chat.stream_chat(session, conv, "问题", embedder=FakeEmbedder(),
                                   store_factory=make_store(settings), llm=fake))
    types = [e["type"] for e in events]
    assert "error" in types and "delta" in types and "done" in types
    msgs = session.execute(
        select(Message).where(Message.conversation_id == conv.id)).scalars().all()
    assert msgs[1].content == "部分"  # 只保存已生成的部分
