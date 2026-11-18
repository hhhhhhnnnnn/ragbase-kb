# ragbase M3（检索问答：SSE 流式 + 引用溯源 + 会话历史）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 打通 RAG 问答闭环：会话管理 → query 检索（回表取引用）→ RAG 提示拼装 → LLM 流式生成 → SSE 事件流（引用/增量/未命中提示/完成）→ 对话消息落库（含 refs_json）。

**Architecture:** 新增 `app/llm.py`（httpx 手写 SSE 对话客户端，与 M2 embedder 同构、同一 MockTransport 测试模式）、`app/rag/prompts.py`（RAG 提示模板）、`app/services/retrieval_service.py`（检索+回表）、`app/services/conversation_service.py`（会话 CRUD）、`app/services/chat_service.py`（编排：检索→拼提示→流式→落库）；新增 `app/api/conversations.py` 与 `app/api/chat.py` 两组路由。LLM/store/embedder 全部参数注入，测试用 FakeChat/FakeEmbedder + 真实 FAISS(tmp)。

**Tech Stack:** 无新增依赖——httpx（流式 SSE 解析手写约 30 行）、sse-starlette（M1 已装，`EventSourceResponse` 原生支持同步生成器）。**LangChain 0.3.x 推迟引入**（偏离 spec Tech Stack 的钉定，见 Approaches；M4 出现 function-calling 流式解析需求时复审）。

**Spec:** `docs/specs/2026-11-12-rag-agent-mcp-base-design.md`（实现其里程碑 3；§7 检索问答流程、§10-6 无命中行为为本计划的直接依据）

## Global Constraints

- 沿用 M1/M2 全部约束（Python ≥3.10,<3.13；pathlib；时间列 `*_time`；`python -m pytest` 从仓库根运行；异常→状态码约定 404/422/502）
- **SSE 事件契约（钉定）**：响应为 `text/event-stream`，事件依次为
  - `refs`：data = `{"refs": [{"chunk_id","file_id","filename","title","score"}, ...]}`（检索命中时最先下发）
  - `no_hit`：检索零命中时下发（取代 refs），随后仍正常流式生成通识回答
  - `delta`：data = `{"text": "<增量文本>"}`（可多帧）
  - `error`：LLM 流中失败时下发 `{"detail": "..."}`，随后流正常关闭
  - `done`：data = `{"message_id": <assistant 行 id 或 null>}`，恒为最后一帧
- **M3 的 prompt 不注入多轮历史**（非目标）：每轮独立检索、独立回答；会话历史本期只做存储与展示
- **无命中行为**（设计 §10-6）：照常生成通识回答、refs 为空，`no_hit` 事件先行；不自动切换模式
- **新配置字段（config.yaml 平铺七项）**：`llm_base_url`（默认 `https://llm.example.com/v1`）、`llm_api_key`（空）、`llm_model`（空——**未配置时 chat 返回 503**）、`llm_temperature`（0.3）、`llm_max_tokens`（2048）、`chat_top_k`（5）、`chat_score_threshold`（None，yaml 写 `null`——None 表示不过滤）
- **score 阈值语义沿用 M2**：L2 距离，`distance <= score_threshold` 保留；参数 `is not None` 判断
- **落库规则**：chat 开始即落 user 消息（commit）；流正常结束落 assistant 消息（content=完整回答、refs_json=refs 列表）；流中 LLM 失败时落**已生成的部分回答**（空则不落）；`tool_calls_json` M3 恒为 NULL
- **LLM 流式协议**：POST `{base_url.rstrip('/')}/chat/completions`，`stream: true`，响应为 SSE 文本流；解析 `data: {json}` 行取 `choices[0].delta.content`，`data: [DONE]` 终止；非 2xx / 网络错误 / 形状异常 → `ChatError`（与 M2 EmbeddingError 同构）
- **生成器同步、端点异步桥接**：service 产出同步生成器，端点交给 `EventSourceResponse`（sse-starlette 内置线程池桥接）
- **M3 范围外**：多轮历史注入 prompt、function calling / 工具调用（M4）、async 改造、流式断点续传、多模型路由

## Approaches（偏离 spec 的显式决策）

| 决策点 | 备选 | 选定 | 理由 |
|---|---|---|---|
| LLM 客户端 | a. langchain-openai ChatOpenAI；b. httpx 手写 SSE | **b** | 与 embedder 同构：MockTransport 全程可测、零新增依赖；langchain 的核心价值（function-calling 流解析）在 M4 才出现，届时复审引入 |
| SSE 生成器 | a. 端点内 async 生成器；b. service 同步生成器 + EventSourceResponse 桥接 | **b** | service 保持纯同步可测；sse-starlette 原生支持同步可迭代对象 |
| prompt 模板存放 | a. config.yaml；b. 模块常量 | **b**（`app/rag/prompts.py`） | 模板含换行结构，yaml 转义反人类；改模板=改代码，符合“配置只放会变的事实”原则 |

## Review Focus

1. **客户端中途断连**：SSE 生成器被取消（GeneratorExit）时必须仍落库部分回答——用 `try/finally` 而非仅在正常路径落库；禁止在 GeneratorExit 后继续 yield。测试难以直接模拟，builder 实现时以 try/finally 结构自证（本计划 Task 4 骨架已内建）。
2. **检索回表竞态**：FAISS 返回的 chunk_id 对应的行可能刚被删除（删除与检索并发）——回表后缺失的 id 直接跳过，不得抛异常。测试见 Task 2 Step 1 的 `test_search_skips_stale_ids`。
3. **score_threshold 传 0.0**：`is not None` 判断（0.0 是合法阈值），不得用真值判断。测试见 Task 2 Step 1 的 `test_search_threshold_zero`。
4. **LLM 空流**（只有 [DONE] 无 delta）：`done.message_id = null`，不落 assistant 行；user 行照常落。测试见 Task 4 Step 1 的 `test_llm_empty_stream_no_assistant_row`。
5. **conversation_id 不存在**：必须在 HTTP 层拒绝（404），不能开一条只含 `error` 事件的 SSE 流。测试见 Task 5 Step 1 的 `test_chat_missing_conversation_404`。

---

### Task 1: 配置扩展 + LLM 流式客户端

**Files:**
- Modify: `app/core/config.py` + `config.yaml`（七个新字段）、`pyproject.toml`（无新依赖，确认 httpx/sse-starlette 已列）
- Create: `app/llm.py`
- Test: `tests/test_llm.py`、`tests/test_config.py`（追加）

**Interfaces:**
- Produces: `ChatError(Exception)`；`class OpenAIChatClient`，`__init__(base_url, api_key, model, temperature=0.3, max_tokens=2048, transport=None)`；`stream(messages: list[dict]) -> Iterator[str]`——messages 元素为 `{"role": "...", "content": "..."}`，POST `{base_url.rstrip('/')}/chat/completions`（body 加 `"stream": true`），解析 SSE `data:` 行取 `choices[0].delta.content`（None 跳过），`data: [DONE]` 终止；非 2xx / `httpx.HTTPError` / 形状异常 → `ChatError`（消息含状态码或原因）
- Produces（Settings 七字段）：`llm_base_url: str = "https://llm.example.com/v1"`、`llm_api_key: str = ""`、`llm_model: str = ""`、`llm_temperature: float = 0.3`、`llm_max_tokens: int = 2048`、`chat_top_k: int = 5`、`chat_score_threshold: float | None = None`

- [ ] **Step 1: Write the failing tests**

`tests/test_config.py` 追加：

```python
def test_m3_config_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.llm_base_url == "https://llm.example.com/v1"
    assert s.llm_api_key == "" and s.llm_model == ""
    assert s.llm_temperature == 0.3 and s.llm_max_tokens == 2048
    assert s.chat_top_k == 5 and s.chat_score_threshold is None
```

`tests/test_llm.py`（新建）：

```python
import httpx
import pytest

from app.llm import ChatError, OpenAIChatClient

_SSE = (
    b'data: {"choices":[{"delta":{"content":"\\u4f60"}}]}\n\n'
    b'data: {"choices":[{"delta":{"content":"\\u597d"}}]}\n\n'
    b"data: [DONE]\n\n"
)


def _client(handler, **kw):
    return OpenAIChatClient(
        base_url="http://t/v1", api_key="sk-test", model="glm-x",
        temperature=0.3, max_tokens=128, transport=httpx.MockTransport(handler), **kw,
    )


def test_stream_yields_deltas_in_order():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append(body)
        assert req.headers["authorization"] == "Bearer sk-test"
        assert req.url.path == "/v1/chat/completions"
        assert body["stream"] is True and body["model"] == "glm-x"
        assert body["messages"][-1] == {"role": "user", "content": "问"}
        return httpx.Response(200, content=iter([_SSE]))

    out = list(_client(handler).stream([
        {"role": "system", "content": "sys"}, {"role": "user", "content": "问"},
    ]))
    assert out == ["你", "好"]
    assert seen[0]["temperature"] == 0.3 and seen[0]["max_tokens"] == 128


def test_http_error_wrapped():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    with pytest.raises(ChatError, match="401"):
        _client(handler).stream([{"role": "user", "content": "x"}])


def test_network_error_wrapped():
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(ChatError):
        _client(handler).stream([{"role": "user", "content": "x"}])


def test_malformed_sse_line_skipped():
    sse = b"data: not-json\n\ndata: {\"choices\":[{\"delta\":{}}]}\n\ndata: [DONE]\n\n"
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=iter([sse]))
    assert list(_client(handler).stream([{"role": "user", "content": "x"}])) == []
```

（文件头 `import json`。）

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_llm.py tests/test_config.py::test_m3_config_defaults -v`
Expected: FAIL（`ModuleNotFoundError: app.llm`；配置字段 AttributeError）

- [ ] **Step 3: Implement**

- `config.py`/`config.yaml`：七字段按 Global Constraints 落全（`chat_score_threshold` 用 `float | None = None`，yaml 模板写 `null` 并注释语义）
- `app/llm.py`：按 Interfaces 实现。解析要点：`resp.iter_lines()` 逐行、`line.startswith("data: ")` 剥前缀；`"[DONE]"` 终止；`json.loads` 失败的行**跳过不抛**（容错，见 `test_malformed_sse_line_skipped`）；`delta.get("content")` 为 None 跳过。URL 用 `base_url.rstrip("/") + "/chat/completions"` 显式拼接（M2 已钉的同款坑）

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_llm.py tests/test_config.py -v`
Expected: PASS（新旧用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/ tests/ config.yaml
git commit -m "feat(llm): streaming openai-compatible chat client and m3 config"
```

---

### Task 2: 检索服务（检索 + 回表）

**Files:**
- Create: `app/services/retrieval_service.py`
- Test: `tests/test_retrieval_service.py`

**Interfaces:**
- Produces: `@dataclass RetrievedChunk(chunk_id: int, file_id: int, filename: str, content: str, meta: dict, score: float)`；`search(session, kb: KB, query: str, *, embedder, store, top_k: int | None = None, score_threshold: float | None = None) -> list[RetrievedChunk]`——embed_query → store.search（参数 None 回退 Settings 的 `chat_top_k`/`chat_score_threshold`）→ 按 id 回表（JOIN kb_file 取 filename）→ **缺失 id 跳过** → 按 score 升序返回

- [ ] **Step 1: Write the failing tests**

`tests/test_retrieval_service.py`：

```python
from sqlalchemy import select

from app.db.models import KBChunk, KBFile
from app.services import ingest_service as ing
from app.services import kb_service as kbs
from app.services import retrieval_service as ret
from tests.fakes import FakeEmbedder, make_store

MD = "# 指南\n\n" + "知识库正文内容。" * 20


def _seed(session, settings):
    kb = kbs.create_kb(session, name="samples", description="d", embed_model="e")
    f = ing.create_file_record(session, "samples", "guide.md", MD.encode())
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)("samples"))
    return kb, f


def test_search_returns_chunks_with_meta(session, settings):
    kb, _ = _seed(session, settings)
    rows = session.execute(select(KBChunk)).scalars().all()
    first = rows[0]
    hits = ret.search(session, kb, first.content, embedder=FakeEmbedder(),
                      store=make_store(settings)("samples"))
    assert hits and hits[0].chunk_id == first.id
    assert hits[0].filename == "guide.md"
    assert hits[0].meta.get("title") == "指南"


def test_search_skips_stale_ids(session, settings):
    # Review Focus #2：索引里的 id 对应行已删除 → 跳过不崩
    kb, f = _seed(session, settings)
    store = make_store(settings)("samples")
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=store)
    rows = session.execute(select(KBChunk)).scalars().all()
    store.add([(99999, [float(len(rows[0].content)), 1.0])])  # 幽灵 id 入索引（模拟竞态残留）
    hits = ret.search(session, kb, rows[0].content, embedder=FakeEmbedder(), store=store)
    assert all(h.chunk_id != 99999 for h in hits)


def test_search_threshold_zero(session, settings):
    # Review Focus #3：0.0 是合法阈值（is not None 判断，不用真值判断）
    kb, f = _seed(session, settings)
    store = make_store(settings)("samples")
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=store)
    hits = ret.search(session, kb, "完全无关的查询文本", embedder=FakeEmbedder(),
                      store=store, top_k=5, score_threshold=0.0)
    assert hits == []  # 距离 0 的才保留；FakeEmbedder 向量长度不同 → 距离必 >0


def test_search_no_hit_returns_empty(session, settings):
    kb, _ = _seed(session, settings)
    hits = ret.search(session, kb, "任何查询", embedder=FakeEmbedder(),
                      store=make_store(settings)("samples"))  # 未摄取 → 空索引
    assert hits == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_retrieval_service.py -v`
Expected: FAIL（`ModuleNotFoundError: app.services.retrieval_service`）

- [ ] **Step 3: Implement**

- `retrieval_service.py`：`search` 流程 = `embedder.embed_query(query)` → `store.search(vec, top_k, score_threshold)` → 收集 chunk_id → `select(KBChunk, KBFile.filename).join(KBFile, KBChunk.file_id == KBFile.id).where(KBChunk.id.in_(ids))` 回表 → 按 store 返回顺序组装 `RetrievedChunk`，**回表缺失的 id 跳过**；`top_k/score_threshold` 为 None 时回退 `get_settings().chat_top_k / chat_score_threshold`

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_retrieval_service.py -v`
Expected: PASS（4 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/services/retrieval_service.py tests/test_retrieval_service.py
git commit -m "feat(services): retrieval search with db join and stale-id tolerance"
```

---

### Task 3: 会话服务 + 会话 API

**Files:**
- Create: `app/services/conversation_service.py`、`app/api/conversations.py`
- Modify: `app/api/schemas.py`（ConversationOut/MessageOut/ConversationCreate）、`app/main.py`（挂 router）
- Test: `tests/test_conversation_api.py`

**Interfaces:**
- Produces:
  - `create_conversation(session, kb_name: str | None, title: str) -> Conversation`（kb_name 非 None 但不存在 → `KbNotFoundError`）
  - `list_conversations(session) -> list[Conversation]`（按 id 倒序，新的在前）
  - `get_conversation(session, cid: int) -> Conversation | None`
  - `get_messages(session, cid: int) -> list[Message] | None`（会话不存在 None；存在返回消息按 id 正序，可能空列表）
  - `delete_conversation(session, cid: int) -> bool`（级联删该会话全部 message 行）
- `conversations_router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])`：
  - `POST ""` body `ConversationCreate(kb_name: str | None = None, title: str = "")` → 200 `ConversationOut`
  - `GET ""` → `list[ConversationOut]`
  - `GET "/{cid:int}/messages"` → `list[MessageOut]` / 404
  - `DELETE "/{cid:int}"` → `{"ok": true}` / 404
- Schema：`ConversationOut(id, title, kb_id, create_time)`、`MessageOut(id, conversation_id, role, content, refs_json, create_time)`（均 from_attributes；**均不暴露 tool_calls_json**——M3 恒空）

- [ ] **Step 1: Write the failing tests**

`tests/test_conversation_api.py`：

```python
CREATE_KB = {"name": "samples", "description": "d", "embed_model": "e"}


def test_create_conversation_without_kb(client):
    r = client.post("/api/v1/conversations", json={"title": "闲聊"})
    assert r.status_code == 200 and r.json()["kb_id"] is None


def test_create_conversation_with_missing_kb_404(client):
    assert client.post("/api/v1/conversations",
                       json={"kb_name": "ghost"}).status_code == 404


def test_messages_roundtrip_and_delete_cascade(client, session):
    client.post("/api/v1/kb", json=CREATE_KB)
    cid = client.post("/api/v1/conversations",
                      json={"kb_name": "samples", "title": "问答"}).json()["id"]
    from app.db.models import Message
    from tests.conftest import _session_rows  # 若无此辅助则直接 select 断言
    session.add(Message(conversation_id=cid, role="user", content="q"))
    session.add(Message(conversation_id=cid, role="assistant", content="a"))
    session.commit()
    msgs = client.get(f"/api/v1/conversations/{cid}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert client.delete(f"/api/v1/conversations/{cid}").json() == {"ok": True}
    assert client.get(f"/api/v1/conversations/{cid}/messages").status_code == 404
    assert client.get("/api/v1/conversations").json() == []


def test_list_conversations_newest_first(client):
    client.post("/api/v1/kb", json=CREATE_KB)
    client.post("/api/v1/conversations", json={"title": "第一"})
    client.post("/api/v1/conversations", json={"title": "第二"})
    titles = [c["title"] for c in client.get("/api/v1/conversations").json()]
    assert titles == ["第二", "第一"]
```

（`_session_rows` 为计划编写时的占位——实现者删掉该 import，直接在测试内 `session.add(...)` + `session.commit()`，与本文件其余用例一致。）

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_conversation_api.py -v`
Expected: FAIL（`ModuleNotFoundError: app.services.conversation_service` 或路由 404）

- [ ] **Step 3: Implement**

- `conversation_service.py` 四函数按 Interfaces；`delete_conversation` 先 `delete(Message).where(...)` 再删会话行，单次 commit
- `conversations.py` 路由 + `main.py` `include_router(conversations_router)`
- `list_conversations` 倒序：`order_by(Conversation.id.desc())`

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_conversation_api.py -v`
Expected: PASS（4 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/ tests/
git commit -m "feat(api): conversation CRUD with message cascade"
```

---

### Task 4: RAG 提示 + chat_service 流式编排

**Files:**
- Create: `app/rag/prompts.py`、`app/services/chat_service.py`
- Modify: `tests/fakes.py`（追加 FakeChat）
- Test: `tests/test_chat_service.py`

**Interfaces:**
- Produces:
  - `app/rag/prompts.py`：`RAG_SYSTEM_PROMPT = "你是知识库问答助手。请仅依据下方资料回答用户问题，并在引用处标注资料编号，如 [1]。\n\n{refs_block}"`；`NO_HIT_SYSTEM_PROMPT = "知识库未命中任何资料。请基于通识回答，并明确说明本次回答未引用知识库资料。"`；`build_refs_block(hits: list[RetrievedChunk]) -> str`——`"\n\n".join(f"[{i}] {filename}｜{title or '未命名片段'}\n{content}")`（i 从 1 起）
  - `chat_service.stream_chat(session, conversation: Conversation, query: str, *, embedder, store_factory, llm, top_k=None, score_threshold=None) -> Iterator[dict]`——同步生成器，事件 dict 形如 `{"type": "refs", "refs": [...]}` / `{"type": "no_hit"}` / `{"type": "delta", "text": ...}` / `{"type": "error", "detail": ...}` / `{"type": "done", "message_id": int | None}`
  - 流程：`conversation.kb_id` 为 None 或检索零命中 → `no_hit` 事件 + `NO_HIT_SYSTEM_PROMPT` + 空 refs；否则 `refs` 事件 + `RAG_SYSTEM_PROMPT.format(refs_block=...)`；user 消息即时落库；`llm.stream([system, user])` 逐 token yield delta 并累积；**正常结束**落 assistant 行（content=累积全文、refs_json=refs 列表）并 yield done；**流中 ChatError** → yield error 事件 → 若部分回答非空则照常落 assistant（refs_json 照存）→ return（流正常关闭）；**GeneratorExit（客户端断连）** → `finally` 落库部分回答（Review Focus #1），不再 yield
  - `done.message_id`：assistant 行 id；空回答不落行 → None（Review Focus #4）

- [ ] **Step 1: Write the failing tests**

`tests/fakes.py` 追加：

```python
from app.llm import ChatError


class FakeChat:
    """脚本化流式对话：按 tokens 顺序产出，可注入 error 与消息捕获。"""

    model = "fake-chat"

    def __init__(self, tokens=("知识库", "回答"), error_after=None):
        self.tokens = list(tokens)
        self.error_after = error_after
        self.captured = []

    def stream(self, messages):
        self.captured.append([dict(m) for m in messages])
        for i, t in enumerate(self.tokens):
            if self.error_after is not None and i >= self.error_after:
                raise ChatError("llm down")
            yield t
```

`tests/test_chat_service.py`：

```python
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
    msgs = session.execute(select(Message).where(Message.conversation_id == conv.id)).scalars().all()
    assert [m.role for m in msgs] == ["user", "assistant"]
    assistant = msgs[1]
    assert assistant.content == "答案如下" and assistant.refs_json[0]["filename"] == "guide.md"
    # system prompt 引用块拼装正确
    system = fake.captured[0][0]
    assert system["role"] == "system" and "[1]" in system["content"] and "知识库正文内容" in system["content"]


def test_stream_no_hit(session, settings):
    kb, conv = _seed_conversation(session, settings)
    fake = FakeChat(tokens=("通识", "回答"))
    events = list(chat.stream_chat(session, conv, "完全无关的查询文本",
                                   embedder=FakeEmbedder(),
                                   store_factory=make_store(settings),
                                   llm=fake, score_threshold=0.0))
    assert events[0]["type"] == "no_hit"
    assert all(e["type"] != "refs" for e in events)
    assert "未命中" in fake.captured[0][0]["content"]
    msgs = session.execute(select(Message).where(Message.conversation_id == conv.id)).scalars().all()
    assert msgs[1].refs_json == []


def test_llm_empty_stream_no_assistant_row(session, settings):
    # Review Focus #4：LLM 空流 → done.message_id None，不落 assistant 行
    kb, conv = _seed_conversation(session, settings)
    fake = FakeChat(tokens=[])
    events = list(chat.stream_chat(session, conv, "问题", embedder=FakeEmbedder(),
                                   store_factory=make_store(settings), llm=fake))
    assert events[-1] == {"type": "done", "message_id": None}
    msgs = session.execute(select(Message).where(Message.conversation_id == conv.id)).scalars().all()
    assert [m.role for m in msgs] == ["user"]


def test_llm_error_yields_error_and_saves_partial(session, settings):
    # 流中 LLM 失败：error 事件 + 已生成的部分回答照常落库
    kb, conv = _seed_conversation(session, settings)
    fake = FakeChat(tokens=("部分", "回答"), error_after=1)
    events = list(chat.stream_chat(session, conv, "问题", embedder=FakeEmbedder(),
                                   store_factory=make_store(settings), llm=fake))
    types = [e["type"] for e in events]
    assert "error" in types and "delta" in types and "done" in types
    msgs = session.execute(select(Message).where(Message.conversation_id == conv.id)).scalars().all()
    assert msgs[1].content == "部分"  # 只保存已生成的部分
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_chat_service.py -v`
Expected: FAIL（`ModuleNotFoundError: app.services.chat_service`）

- [ ] **Step 3: Implement**

按 Interfaces 实现。骨架纪律：整个生成器体包 `try: ... finally:`——**落库放 finally**（Review Focus #1：GeneratorExit 也落库），finally 内只做 DB 写（不 yield，GeneratorExit 后禁止 yield）；`except ChatError` 在 try 内单独分支处理 error 事件；refs/no_hit 分支在循环外先判。

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_chat_service.py -v`
Expected: PASS（4 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/rag/prompts.py app/services/chat_service.py tests/
git commit -m "feat(services): rag chat streaming with refs, no-hit and partial save"
```

---

### Task 5: /api/v1/chat SSE 端点 + LLM 依赖

**Files:**
- Create: `app/api/chat.py`
- Modify: `app/api/deps.py`（`get_llm`）、`app/api/schemas.py`（`ChatIn`）、`app/main.py`（挂 chat_router）
- Test: `tests/test_chat_api.py`

**Interfaces:**
- Produces:
  - `deps.get_llm() -> OpenAIChatClient`（`llm_model` 为空 → `HTTPException(503, "LLM 未配置")`）
  - `chat_router = APIRouter(prefix="/api/v1/chat", tags=["chat"])`；`POST ""` body `ChatIn(conversation_id: int, query: str, top_k: int | None = None, score_threshold: float | None = None)` → `EventSourceResponse`（`media_type="text/event-stream"`）
  - 事件序列化：`yield {"event": e["type"], "data": json.dumps({k: v for k, v in e.items() if k != "type"}, ensure_ascii=False)}`
  - `conversation_id` 不存在 → `HTTPException(404)`（**HTTP 层拒绝，不开 SSE 流**，Review Focus #5）
  - 会话 `kb_id` 对应库不存在（被删）→ 按无库处理（no_hit 流程）

- [ ] **Step 1: Write the failing tests**

`tests/test_chat_api.py`：

```python
CREATE = {"name": "samples", "description": "d", "embed_model": "e"}
MD = "# 指南\n\n" + "知识库正文内容。" * 20


def _seed(client, session, settings):
    from app.services import ingest_service as ing
    from app.services import kb_service as kbs
    from tests.fakes import FakeEmbedder

    kbs.create_kb(session, name="samples", description="d", embed_model="e")
    f = ing.create_file_record(session, "samples", "guide.md", MD.encode())
    ing.ingest_file(session, kbs.get_kb(session, "samples"), f,
                    embedder=FakeEmbedder(), store=make_store(settings)("samples"))
    cid = client.post("/api/v1/conversations",
                      json={"kb_name": "samples", "title": "问答"}).json()["id"]
    return cid


def test_chat_sse_event_stream(client, session, settings):
    cid = _seed(client, session, settings)
    r = client.post("/api/v1/chat", json={"conversation_id": cid, "query": "知识库正文内容是什么？"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "event: refs" in r.text and "event: delta" in r.text and "event: done" in r.text
    assert '"filename": "guide.md"' in r.text.replace("\\u5f15\\u5bfc", "引导") or "guide.md" in r.text


def test_chat_missing_conversation_404(client):
    # Review Focus #5：HTTP 层拒绝，不开 SSE 流
    r = client.post("/api/v1/chat", json={"conversation_id": 999999, "query": "q"})
    assert r.status_code == 404
    assert "event:" not in r.text


def test_chat_messages_persisted_via_api(client, session, settings):
    cid = _seed(client, session, settings)
    client.post("/api/v1/chat", json={"conversation_id": cid, "query": "知识库正文内容是什么？"})
    msgs = client.get(f"/api/v1/conversations/{cid}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["refs_json"] and msgs[1]["refs_json"][0]["filename"] == "guide.md"
```

（文件头补 `from tests.fakes import make_store`。）

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_chat_api.py -v`
Expected: FAIL（`ModuleNotFoundError: app.api.chat` 或 404）

- [ ] **Step 3: Implement**

- `deps.py` 追加 `get_llm()`（含 503 校验）
- `chat.py`：路由内先 `conversation_service.get_conversation` 判 404 → 定义 `def gen(): yield from chat_service.stream_chat(...)` → `return EventSourceResponse(gen(), media_type="text/event-stream")`
- `schemas.py` 追加 `ChatIn(conversation_id: int, query: str = Field(min_length=1), top_k: int | None = None, score_threshold: float | None = None)`
- `main.py` 挂 `chat_router`

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_chat_api.py -v`
Expected: PASS（3 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/ tests/
git commit -m "feat(api): sse chat endpoint with refs and llm dependency"
```

---

### Task 6: README M3 章节 + 验收

**Files:**
- Modify: `README.md`（M3 状态、对话 API 一览、SSE 事件契约表、PowerShell SSE 消费提示、验收口径）

**Interfaces:**
- Produces: 文档完整交付。验收口径三条：① 全量测试绿；② 真实启动后用 curl `-N` 消费 `/api/v1/chat` 流，事件顺序 refs/delta/done 正确、消息落库可在 conversations 接口看到；③ 用户提供真实 LLM/Embedding 端点后（`llm_*` 与 `embedding_*` 配置），同一流程对真实云 API 跑通一次（用户侧验收，不阻塞任务）

- [ ] **Step 1: 全量回归**

Run: `python -m pytest -v`
Expected: PASS（全绿）

- [ ] **Step 2: README 扩写并提交**

内容五块：状态行更新为 M3 完成；对话 API 一览（会话四接口 + chat SSE）；**SSE 事件契约表**（refs/no_hit/delta/error/done 各自的 data 形状与出现顺序）；PowerShell 消费 SSE 提示（`Invoke-WebRequest -TimeoutSec` 或 `curl.exe -N`）；无命中行为说明（no_hit 后仍通识回答）。

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: m3 chat api and sse event contract"
```
