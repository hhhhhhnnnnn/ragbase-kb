# ragbase M4（Agent 模块：tool_registry + 内置工具 + 工具事件流）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
> **执行模式：** M2 模式——**开发者实现 `app/**` 全部代码；助手实现 `tests/**` 全部测试并评审修复**；所有 git 提交由开发者掌控（助手不自行 commit/push）。

**Goal:** 给 chat 流式问答装上 Agent 能力：工具注册机制（tool_registry）+ 三个内置工具（联网搜索/时间/计算器）+ 自写轻量 function-calling 执行循环（tool_calls 原生协议），工具调用过程以 SSE 事件流透出，并把三模式（rag / agent / agent_with_kb）接入 chat 端点。

**Architecture:** 新增 `app/agent/` 包：`tool_registry.py`（注册表）、`tools/`（内置工具：time / calculator / web_search）、`agent_service.py`（执行循环 + 三模式分发）。LLM 客户端（`app/llm.py`）扩展 `stream_with_tools`——langchain `bind_tools` 自动生成工具 schema、流式产出增量、合并 chunk 返回含 `tool_calls` 的最终 AIMessage。Agent 循环消费该生成器（`yield from` 接收最终消息），有 tool_calls 就执行工具并回灌，没有就落库收尾。`tests/fakes.py` 的 FakeChat 同步扩展脚本化 tool_calls 能力。

**Tech Stack:** 无新增依赖——langchain(-openai) 已装（M3），bind_tools 自动转换工具 schema；联网搜索用 httpx 直连 provider API（与 embedder 同款模式）。

**Spec:** `docs/specs/2026-11-12-rag-agent-mcp-base-design.md`（实现其里程碑 4；§10-1 三模式、Agent 协议=原生 function calling、工具清单为直接依据）

## Global Constraints

- 沿用 M1–M3 全部约束（Python ≥3.10,<3.13；时间列 `*_time`；`python -m pytest` 从仓库根运行；异常→状态码约定；`is not None` 参数回退）
- **Agent 协议 = 原生 function calling**（设计 §10-2 已钉）：不做 ReAct 文本协议兜底；主力模型必须支持 `tools` 参数
- **执行循环自写**（设计 §8 倾向）：不用 langchain AgentExecutor；但**工具 schema 由 langchain `bind_tools` 自动转换**（BaseTool → OpenAI tools 格式），不手写 JSON schema
- **三模式语义**（设计 §10-1）：`rag`=进循环前强制检索拼引用（M3 现行为，无工具）；`agent`=纯工具不检索；`agent_with_kb`=「检索知识库」作为工具由模型自主调用。**ChatIn.mode 默认值 = `agent_with_kb`**（设计钉定；M3 chat 测试将迁移为显式 `mode="rag"`）
- **SSE 事件契约扩展（在 M3 五事件之上新增两个）**：
  - `tool_call`：data = `{"name": "...", "args": {...}}`（Agent 决定调用工具时下发）
  - `tool_result`：data = `{"name": "...", "result": "<截断到500字符的结果文本>"}`（工具执行完下发）
  - 既有 `refs/no_hit/delta/error/done` 语义不变；`done` 仍恒为末帧
- **工具失败不炸流**：工具执行抛异常 → `tool_result` 事件返回错误摘要文本（Agent 可据此向用户解释或换路），流程继续——工具失败是"模型可见的信息"，不是服务端故障
- **落库规则扩展**：assistant 消息的 `tool_calls_json` 开始启用——存 ` [{"name": ..., "arguments": {...}}, ...]`（本轮实际发生的工具调用序列，多轮则合并累计）；`MessageOut` 同步暴露该字段
- **执行循环上限**：`agent_max_rounds` 配置（默认 8）——超过即强制收尾（追加一条 system 提示"请直接总结回答，不再调用工具"后走最后一轮无工具流）
- **新配置字段（config.yaml 平铺三项）**：`search_provider`（默认 `"tavily"`）、`search_api_key`（默认空）、`agent_max_rounds`（默认 8）
- **联网搜索未配置/失败不炸流**：api_key 为空或请求失败 → 工具返回明确文本（"搜索未配置/搜索失败：原因"），Agent 转述给用户
- **M3 测试迁移**：`tests/test_chat_api.py` 的 M3 用例改为显式 `mode: "rag"`（行为不变），避免默认值切换造成的语义漂移
- **M4 范围外**：MCP 工具来源（M5）、前端工具选择 UI、并行工具执行（本轮串行）、多模型路由

## Approaches

| 决策点 | 备选 | 选定 | 理由 |
|---|---|---|---|
| 执行循环 | a. langchain AgentExecutor；b. 自写循环 | **b**（设计 §8 倾向） | 事件流格式我们自定义（tool_call/tool_result SSE），AgentExecutor 的事件模型对不上还得写适配层；自写循环 60 行内可控。工具 schema 仍借 langchain bind_tools——两全 |
| 工具定义形态 | a. 纯函数+手写 JSON schema；b. langchain BaseTool/StructuredTool | **b** | bind_tools 自动转 schema；StructuredTool 从函数+pydantic 推导参数校验，零手写 |
| 流式与工具调用并存 | a. 非流式（攒完整回复再处理 tool_calls）；b. 流式产出增量 + 合并 chunk 取最终消息 | **b** | M3 的 delta 体验不能丢；langchain 的 AIMessageChunk 支持 `+` 合并，`tool_call_chunks` 随之拼装完整——合并后取 `.tool_calls` |
| 检索作为工具 | a. agent_with_kb 下预检索注入 system；b. 注册 `search_knowledge_base` 工具由模型自主调用 | **b**（设计 §10-1 钉定） | 模型自主决定"要不要查、查什么"——这才是 agent_with_kb 与 rag 的本质区别 |

## Review Focus

1. **tool_calls 流式拼装**：多个工具并发调用时 chunk 按 `index` 合并——用 langchain chunk 相加（`reduce(add)`）而不是手工按字段拼装，否则多工具场景必错。测试见 Task 3 Step 2 的 `test_stream_with_tools_returns_complete_tool_calls`（双工具脚本）。
2. **循环终止**：模型连续请求工具达到 `agent_max_rounds` → 强制收尾不再崩/不死循环。测试见 Task 4 Step 2 的 `test_agent_loop_respects_max_rounds`。
3. **工具异常不炸流**：工具抛异常 → `tool_result` 事件带错误摘要、Agent 继续收尾。测试见 Task 4 Step 2 的 `test_tool_exception_becomes_result`。
4. **delta 与 tool_call 混合输出**：模型可能边输出文本边发 tool_calls（中间轮）——delta 照发、tool_call 照发，最终轮无 tool_calls 的文本才是最终回答。测试见 Task 4 Step 2 的 `test_interim_text_before_tool_call`。
5. **模式隔离**：`mode="agent"` 不得产生 refs/no_hit 事件（不检索）；`mode="rag"` 不得绑定工具。测试见 Task 5 Step 2 的 `test_agent_mode_no_refs` 与 `test_rag_mode_no_tool_events`。

---

### Task 1: ToolRegistry + 时间/计算器工具

**Files:**
- Create: `app/agent/__init__.py`、`app/agent/tool_registry.py`、`app/agent/tools/__init__.py`、`app/agent/tools/time_tool.py`、`app/agent/tools/calculator_tool.py`
- Test: `tests/test_tool_registry.py`（助手）

**Interfaces:**
- Produces: `tool_registry = ToolRegistry()` 单例（模块级）；`ToolRegistry.register(tool: BaseTool) -> BaseTool`、`.get(name: str) -> BaseTool | None`、`.all() -> list[BaseTool]`、`.names() -> list[str]`
- 内置工具（langchain `StructuredTool`，从函数+pydantic 参数自动推导 schema）：
  - `get_current_time()` → `"2026-11-19 15:30:00"`（无参，本地时区）
  - `calculator(expression: str) -> str`——ast 安全求值（只允许数字与 `+ - * / ( ) ** %`，禁止名称/调用），非法表达式返回错误文本而非抛异常

**编写要点（开发者）：**

- 注册表本体就是 dict + 三方法；装饰器用法：`@tool_registry.register` 直接装饰 StructuredTool 工厂函数的返回值（`tool_registry.register(calculator_tool())` 亦可）
- calculator 用 `ast.parse(expression, mode="eval")` 后遍历 AST 白名单节点（BinOp/UnaryOp/Constant/括号），任何其他节点类型 → `ValueError("不支持的表达式")` → 工具捕获返回错误文本。**绝不使用 `eval()`**
- 工具 docstring 写清楚用途与参数说明——langchain 转 tool schema 时描述直接来自 docstring，模型"会不会用工具"很大程度取决于这段文字质量

**Steps:**

- [ ] Step 1（开发者）：实现四个文件
- [ ] Step 2（助手）：写 `tests/test_tool_registry.py`——注册/重名覆盖策略（重名 raise `ValueError`）/get 未命中 None/all 列表、calculator 四则运算/除零/非法表达式（`__import__("os")` 注入尝试）/time 工具返回可解析时间格式
- [ ] Step 3：跑测试至全绿（`python -m pytest tests/test_tool_registry.py -v`）
- [ ] Step 4（开发者）：`git commit -m "feat(agent): tool registry with time and calculator builtin tools"`

---

### Task 2: 联网搜索工具（可插拔 provider）

**Files:**
- Create: `app/agent/tools/web_search.py`
- Modify: `app/core/config.py` + `config.yaml`（`search_provider` / `search_api_key` / `agent_max_rounds` 三字段）
- Test: `tests/test_web_search.py`（助手）

**Interfaces:**
- Produces: `web_search(query: str) -> str`（注册为工具 `web_search`，参数 `query`）——内部按 `settings.search_provider` 分发到后端实现；结果拼为编号文本（`[1] 标题: 摘要 (URL)` 格式，最多 5 条）；**api_key 为空** → 返回 `"联网搜索未配置（search_api_key 为空）"`；**请求失败/超时** → 返回 `"联网搜索失败: <原因>"`——两者都不抛异常（Agent 转述即可）
- Provider 契约：`_search_tavily(query, api_key, http_client) -> list[dict]`（title/url/content 键）等，每后端一个私有函数 + `_PROVIDERS: dict[str, Callable]` 分发表；**加新后端 = 加一个函数 + 表里一行**
- 测试注入口：`web_search(query, transport=None)` 透传 httpx MockTransport（同 M2 embedder 模式）

**编写要点（开发者）：**

- tavily API：POST `https://api.tavily.com/search`，body `{"api_key": ..., "query": ..., "max_results": 5}`，响应 `results[]` 每项含 `title/url/content`
- httpx.Client(timeout=10, transport=transport) 每次调用新建（工具调用频率低，简单优先）
- **未配置/失败的文本返回是合同**：Agent 依赖"工具永远返回字符串"来维持对话流，抛异常会触发 tool_result 错误路径——两一种都可以，但本工具选择文本返回（信息量更大）

**Steps:**

- [ ] Step 1（开发者）：实现 + 配置三字段
- [ ] Step 2（助手）：写测试——tavily 成功（MockTransport 断言 body 含 api_key/query/max_results、结果格式）、401 → "联网搜索失败" 文本、空 key → "未配置" 文本、`agent_max_rounds` 配置默认 8
- [ ] Step 3：跑测试至全绿
- [ ] Step 4（开发者）：`git commit -m "feat(agent): pluggable web search tool"`

---

### Task 3: LLM 客户端扩展 `stream_with_tools`

**Files:**
- Modify: `app/llm.py`（`OpenAIChatClient` 增方法）
- Modify: `tests/fakes.py`（FakeChat 扩展，助手）
- Test: `tests/test_llm.py`（追加，助手）

**Interfaces:**
- Produces: `OpenAIChatClient.stream_with_tools(messages: list[dict], tools: list[BaseTool]) -> Generator[str, None, AIMessage]`——yield 增量文本（`chunk.text` 或 str，非空才 yield）；**返回值**为合并后的最终 `AIMessage`（含 `.content` 与 `.tool_calls`）；异常 → `ChatError`
- 合并算法：`chunks = list(self._lc.bind_tools(tools).stream(lc_msgs))`；`final = chunks[0]`，`for c in chunks[1:]: final = final + c`（langchain chunk 相加自动按 index 拼 tool_call_chunks）；空流返回 `AIMessage(content="")`
- FakeChat 扩展（鸭子兼容同签名）：`__init__(tokens, tool_script=None, error_after=None)`——`tool_script: list[dict]` 每项 `{"name":..., "arguments": {...}}` 描述"第几轮调用什么工具"；`stream_with_tools(messages, tools)` 按 script 顺序 yield 无增量文本、**返回**带 `tool_calls` 的假 AIMessage；script 耗尽后转为纯文本 token 流返回无工具 AIMessage；`captured` 捕获 messages 与 tools 名单

**编写要点（开发者）：**

- `bind_tools(tools)` 返回新的 Runnable，不修改原 client——每次循环重新 bind（工具列表本轮可能变化）
- 合并空 chunks 防御：`reduce(operator.add, chunks) if chunks else AIMessage(content="")`
- 真端点的 `chunk.tool_calls` 拼装验证留给真实端点验收（MockTransport 无法模拟 langchain 内部 chunk 合并——这就是为什么用 langchain：它替我们拼）

**Steps:**

- [ ] Step 1（开发者）：实现 `stream_with_tools`
- [ ] Step 2（助手）：写测试——纯文本流返回 AIMessage(content=拼接)、双工具脚本流返回完整 tool_calls（RF#1）、异常 → ChatError
- [ ] Step 3：跑测试至全绿
- [ ] Step 4（开发者）：`git commit -m "feat(llm): tool-calling streaming support"`

---

### Task 4: Agent 执行循环（三模式分发）

**Files:**
- Create: `app/services/agent_service.py`
- Test: `tests/test_agent_service.py`（助手）

**Interfaces:**
- Produces: `stream_agent_events(session, conversation, query, *, mode: str, embedder, store_factory, llm, top_k=None, score_threshold=None) -> Iterator[dict]`
- 三模式行为：
  - `mode="rag"`：直接 `yield from chat_service.stream_chat(...)`（M3 行为原样复用，无工具）
  - `mode="agent"` / `"agent_with_kb"`：进入执行循环（`agent_with_kb` 的工具集额外注册 `search_knowledge_base` 工具——包装 `retrieval_service.search`，参数 `query: str`，返回编号引用文本；工具执行时把 hits 存入上下文，循环结束后 refs_json 使用最后一次检索的 refs）
  - 非法 mode → `ValueError`（API 层 422）
- 执行循环（伪代码，照此实现）：

```python
messages = [{"role": "system", "content": agent_system_prompt(tools)},
            {"role": "user", "content": query}]
tool_calls_log = []
for round in range(s.agent_max_rounds):
    final = yield from llm.stream_with_tools(messages, tools)
    if final.tool_calls:
        yield {"type": "delta", "text": final.text} if final.text else None  # 中间文本照发
        messages.append({"role": "assistant", "content": final.text,
                         "tool_calls": [...]})                               # langchain 原生格式
        for tc in final.tool_calls:
            yield {"type": "tool_call", "name": tc["name"], "args": tc["args"]}
            result_text = safe_execute(tc)          # 工具异常 → "工具执行失败: <原因>"
            yield {"type": "tool_result", "name": tc["name"], "result": result_text[:500]}
            messages.append(ToolMessage(content=result_text, tool_call_id=tc["id"]))
            tool_calls_log.append({"name": tc["name"], "arguments": tc["args"]})
        continue
    break
# 达到 max_rounds 强制收尾：messages 追加 system("请直接总结回答，不再调用工具")，
# 无工具 bind 再流一轮，产出最终回答
# 落库：user 行 + assistant 行(content=最终文本, tool_calls_json=tool_calls_log, refs_json=kb 工具的 refs)
# 事件：delta×N（每轮的文本增量）→ tool_call/tool_result → done(message_id)
```

（`yield None` 是非法事件——伪代码笔误，实现时中间文本直接 `yield {"type": "delta", "text": final.text}`，仅非空时发。）

**编写要点（开发者）：**

- `safe_execute`：`registry.get(name)` 未注册 → "未注册工具"；执行异常 → "工具执行失败: {exc}"——都返回文本进 ToolMessage
- refs 语义：`search_knowledge_base` 工具执行时把 `retrieval_service.search` 的 hits 转成 refs 结构存到循环外层变量；多轮多次调用取**最后一次**；assistant 落库时 refs_json 使用它
- ToolMessage 的 `tool_call_id` 必须与 assistant 消息 tool_calls 的 id 一致（OpenAI 协议要求）
- 落库沿用 M3 纪律：user 即时落库；assistant 与 done 在生成器尾部；**try/finally + saved 标志**兜底断连（GeneratorExit 落部分）

**Steps:**

- [ ] Step 1（开发者）：实现 `stream_agent_events`（三模式 + 循环 + 落库）
- [ ] Step 2（助手）：写测试——命中脚本完整事件序列（delta/tool_call/tool_result/done + tool_calls_json 落库）、max_rounds 强制收尾、工具异常转 result 文本、中间文本先于 tool_call、`agent` 模式无 refs/no_hit 事件、非法 mode ValueError
- [ ] Step 3：跑测试至全绿
- [ ] Step 4（开发者）：`git commit -m "feat(services): agent execution loop with three chat modes"`

---

### Task 5: API 接线（mode 参数 + M3 测试迁移）

**Files:**
- Modify: `app/api/schemas.py`（ChatIn 加 `mode`）、`app/api/chat.py`（分发到 chat_service 或 agent_service）、`app/api/schemas.py`（MessageOut 暴露 `tool_calls_json`）、`tests/test_chat_api.py`（M3 用例迁移 + 新增 mode 用例，助手）
- Test: `tests/test_chat_api.py`（助手）

**Interfaces:**
- `ChatIn` 追加 `mode: Literal["rag", "agent", "agent_with_kb"] = "agent_with_kb"`
- chat 端点：`mode == "rag"` → `chat_service.stream_chat`；否则 → `agent_service.stream_agent_events`（非法 mode 由 ChatIn Literal 校验 → 422，service 层 ValueError 兜底）
- `MessageOut` 追加 `tool_calls_json: list | None`

**编写要点（开发者）：**

- chat 端点的分发只是一个 if——两个 service 的事件契约完全一致（这是 M4 设计的核心收益）
- M3 测试迁移：`test_chat_sse_event_stream` / `test_chat_messages_persisted_via_api` 的请求 body 加 `"mode": "rag"`（断言不变——行为与 M3 完全一致）；新增用例 `test_chat_agent_mode_tool_events`（FakeChat tool_script 双工具 → 断言 tool_call/tool_result 事件出现在 SSE 文本中）

**Steps:**

- [ ] Step 1（开发者）：实现 ChatIn.mode / 端点分发 / MessageOut
- [ ] Step 2（助手）：迁移 M3 用例 + 新增 agent mode 用例
- [ ] Step 3：跑测试至全绿
- [ ] Step 4（开发者）：`git commit -m "feat(api): chat mode dispatch with agent tool events"`

---

### Task 6: README M4 章节 + 验收

**Files:**
- Modify: `README.md`

**Steps:**

- [ ] Step 1（助手）：全量回归
- [ ] Step 2（开发者/助手协作）：README 补 M4 状态、三模式说明、工具清单、SSE 事件契约表追加 tool_call/tool_result、配置三字段
- [ ] Step 3（开发者）：`git commit -m "docs: m4 agent mode and tool events"`

## 验收口径

1. 全量测试绿（预计 ≥110 个用例）
2. 真实启动后：`mode="agent_with_kb"` 提问 → SSE 流中可见 `tool_call(search_knowledge_base)` → `tool_result` → `delta` → `done`，refs_json 落库
3. `mode="agent"` 提问"现在几点了" → `tool_call(get_current_time)` → 回答含当前时间
4. 联网搜索：配置 tavily key 后 `mode="agent"` 问时效性问题 → web_search 工具真实调用（用户侧验收，等 key）
