# ragbase M5（MCP 模块：连接管理 CRUD + 三种传输 client + 工具合流）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
> **执行模式：** M2 模式——**开发者实现 `app/**` 全部代码；助手实现 `tests/**` 全部测试并评审修复**；所有 git 提交由开发者掌控（助手不自行 commit/push）。

**Goal:** 给 Agent 装上外部工具生态：MCP server 连接配置 CRUD（常驻 DB）、三种传输（stdio / SSE / Streamable HTTP）的 client、MCP 工具包装为 langchain StructuredTool 合流进 agent 执行循环；连接失败跳过 + SSE 警告事件，不整体失败。

**Architecture:** 新增 `app/mcp/` 包：`runner.py`（请求级常驻事件循环线程——MCP SDK 是 async-only，我们的执行循环是同步生成器，用 `asyncio.run_coroutine_threadsafe` 桥接）、`client.py`（三种传输的连接分发 + list_tools + call_tool + 请求级生命周期句柄 McpBundle）、`adapter.py`（inputSchema → 动态 pydantic 模型、工具包装与命名）。连接配置复用设计 §6 钉定的 `MCPConnection` 表（`mcp_connection`，模型已建）+ `mcp_service` + `/api/v1/mcp` CRUD 路由。`agent_service` 构造工具集时合流 enabled server 的工具，警告以 `mcp_warning` SSE 事件下发，finally 关闭全部连接。

**Tech Stack:** 官方 `mcp` python-sdk（新增依赖 `mcp>=1.8,<2`，设计 §5 钉 ≥1.8 含 streamable HTTP client；stdio_client / sse_client / streamablehttp_client + ClientSession）；langchain StructuredTool（M4 已装）。**不引入 langchain-mcp-adapters**（包装逻辑自管，减一层依赖）。

**Spec:** `docs/specs/2026-11-12-rag-agent-mcp-base-design.md`（实现其里程碑 5；§7 MCP 行、§10-8 连接失败行为、§7 stdio env 透传为直接依据）

## Global Constraints

- 沿用 M1–M4 全部约束（Python ≥3.10,<3.13；时间列 `*_time`；`python -m pytest` 从仓库根运行；异常→状态码约定；`is not None` 参数回退；SSE `done` 恒末帧）
- **连接失败不整体失败**（设计 §10-8）：某 enabled server 连接/列举失败 → 跳过该 server、SSE 下发 `mcp_warning`，其余 server 与内置工具照常
- **stdio env 直接透传** DB 存的值，参数列表不做任何截断（设计 §7）——不合并 os.environ、不裁剪
- **生命周期 = 请求级**（设计 §7）：对话请求开始建 client + `list_tools`，请求结束（含断连 GeneratorExit）关闭全部会话与事件循环
- **工具命名**：`mcp_{server_name}_{tool_name}`；`server_name` 先 sanitize 成 `[A-Za-z0-9_-]`（非法字符→`_`，结果为空→`server{id}`）；sanitize 后与已有工具（内置/检索/其他 server）重名 → 跳过该工具 + `mcp_warning`，**不覆盖**
- **SSE 新事件**：`mcp_warning`，data = `{"server": "...", "detail": "..."}`；非致命，流继续；既有事件语义不变
- **PUT 语义**：`name` / `transport` 建立后不可改（改 = 删除重建，避免半改状态）；`enabled / url / command / args / env / headers` 可更新——Update schema 不含 name/transport 且 `extra="forbid"`（沿用 KbUpdate 惯例）
- **校验规则**：stdio 必须有 `command`；sse / streamable_http 必须有 `url`；违反 → 422；`transport` 用 `Literal["stdio", "sse", "streamable_http"]`
- **测试不依赖网络**：协议级测试用官方 SDK 的 in-memory session（FastMCP 内存直连，SDK 自测同款）；传输参数正确性用可注入的 fake transport factory 断言
- **依赖安装**：`pip install -e ".[dev]" -i https://pypi.tuna.tsinghua.edu.cn/simple/`
- **M5 范围外**：OAuth/认证型 server、工具调用重试策略（固定 30s 超时）、MCP resources/prompts（只做 tools）、前端

## Approaches

| 决策点 | 备选 | 选定 | 理由 |
|---|---|---|---|
| async↔sync 桥接 | a. 每次工具调用 `asyncio.run` 短连接；b. 请求级常驻事件循环线程 + `run_coroutine_threadsafe` | **b** | 会话必须跨多轮工具调用存活（请求级生命周期）；短连接每次重连且 stdio 子进程反复拉起，开销不可接受 |
| SDK 封装层 | a. langchain-mcp-adapters；b. 自己包装 StructuredTool | **b** | 设计明确「包装为 LangChain StructuredTool」自管；adapters 多一层依赖且命名/降级策略不可控 |
| 工具参数 schema | a. 手写 JSON Schema；b. inputSchema → `pydantic.create_model` → bind_tools 转 | **b** | M4 已钉「schema 由 langchain 转」；我们只做 JSON Schema→pydantic 一步 |
| 警告事件形态 | a. 复用 error 事件；b. 新增 `mcp_warning` | **b** | error 语义 = LLM/服务端故障（有 error 分支落库语义）；MCP 跳过是降级继续（§10-8「警告」），前端展示级别不同 |

## Review Focus

1. **桥接死锁**：`run_coroutine_threadsafe(...).result()` 若在事件循环线程自身调用 → 永久死锁。`LoopRunner.run` 只能从非 loop 线程调用（FastAPI sync 线程池 / SSE 生成器线程）。测试见 Task 2 `test_runner_runs_coroutines_from_foreign_thread`。
2. **连接失败跳过**：server A 连不上、B 正常 → `mcp_warning(A)` + B 的工具仍可被调用。测试见 Task 2 `test_broken_transport_produces_warning`（一坏一好：坏的进 warnings、好的工具仍在 bundle.tools）。
3. **重名不覆盖**：MCP 工具 sanitize 后与内置工具同名 → 跳过 + warning，内置不受污染。测试见 Task 2 `test_existing_names_collision_skipped`。
4. **inputSchema 怪形状**：无 properties / 未知 type / 空 schema → 回退可调用（空模型或 str 兜底），不炸。测试见 Task 2 `test_jsonschema_edge_shapes`。
5. **断连不泄漏**：SSE GeneratorExit 后 finally 关闭 bundle（sessions + runner），stdio 子进程不残留。测试见 Task 3 `test_bundle_closed_on_generator_exit`。

---

### Task 1: MCPConnection 模型 + CRUD API

**Files:**
- Modify: `app/db/models.py`（`MCPConnection` **已建**——与设计 §6 列清单逐字段吻合，无需改动）、`app/api/schemas.py`（加 3 个 schema）、`app/main.py`（挂路由）、`app/services/errors.py`（加 `McpExistsError`）
- Create: `app/services/mcp_service.py`、`app/api/mcp.py`
- Test: `tests/test_mcp_api.py`（助手）

**Interfaces:**
- Model（设计 §6 钉定，已建）：`MCPConnection` / 表 `mcp_connection`——`id`、`server_name`(unique)、`transport`(stdio/sse/streamable_http)、`command`、`args_json`、`url`、`headers_json`、`env_json`、`cwd`、`timeout`(默认 30)、`enabled`(默认 True)、`description`；**无时间列**（设计列清单显式给出，不含）
- Produces: `mcp_service.create_mcp_connection(session, data: McpConnectionCreate) -> MCPConnection`（重名 → `errors.McpExistsError`）、`list_mcp_connections(session) -> list`（id 升序）、`get_mcp_connection(session, sid) -> MCPConnection | None`（`session.get`）、`update_mcp_connection(session, conn, data: McpConnectionUpdate) -> MCPConnection`、`delete_mcp_connection(session, conn) -> None`
- Produces: 路由 `/api/v1/mcp`——POST "" 创建（重名 409）、GET "" 列表、GET/PUT/DELETE `/api/v1/mcp/{sid:int}`（不存在 404；DELETE 返回 `{"ok": true}`）——状态码与返回风格与 kb 路由完全一致
- Produces: schemas——`McpConnectionCreate(server_name, transport: Literal["stdio","sse","streamable_http"], command=None, args: list[str]|None, env: dict[str,str]|None, url=None, headers: dict[str,str]|None, cwd=None, timeout: int = 30, enabled: bool = True, description: str = "")`；`model_validator(mode="after")` 联动校验：stdio 缺 command / sse|streamable_http 缺 url → ValueError（FastAPI 映射 422）；`McpConnectionUpdate(enabled/url/command/args/env/headers/cwd/timeout/description` 全 optional + `extra="forbid"`——传 `server_name`/`transport` → 422`)；`McpConnectionOut(ConfigDict(from_attributes=True))` 字段名直接用列名 `args_json/env_json/headers_json`（与 `MessageOut.refs_json` 惯例一致）
- service 层入参传 schema 对象（11 个字段，逐关键字传参太长）；transport↔command/url 联动校验只在 schema 层做（422 自动），service 不重复

- [ ] Step 1（开发者）：实现 service + 路由 + schemas + errors + main 挂载
- [ ] Step 2（助手）：`tests/test_mcp_api.py`——CRUD 全套（create→list→get→PUT 改 enabled→DELETE→get 404）、重名 409、stdio 缺 command 422、sse 缺 url 422、Update 传 server_name → 422、非法 transport → 422、timeout 默认 30 落库
- [ ] Step 3：全绿
- [ ] Step 4（开发者）：`git commit -m "feat(mcp): connection registry CRUD"`

---

### Task 2: MCP client 层（LoopRunner + 三传输 + StructuredTool 适配）

**Files:**
- Modify: `pyproject.toml`（dependencies 加 `mcp>=1.0,<2`）
- Create: `app/mcp/__init__.py`、`app/mcp/runner.py`、`app/mcp/client.py`、`app/mcp/adapter.py`
- Test: `tests/test_mcp_client.py`（助手）

**Interfaces:**
- Produces: `LoopRunner`（runner.py）——`__init__(timeout: float = 30)`、`start()`（幂等，后台线程跑事件循环）、`run(coro, timeout=None) -> Any`（`run_coroutine_threadsafe(...).result(timeout)`）、`close()`（停循环 join，幂等；close 后 run → `RuntimeError("runner closed")`）；支持 `with` 语句
- Produces: `client.open_bundle(db_session, runner, existing_names: set[str] | None = None, transport_factories: dict | None = None) -> McpBundle`——遍历 enabled `MCPConnection`：连接 → `ClientSession` initialize → `list_tools` → 包装；**单 server 失败 → warnings 累积并跳过**；`McpBundle(tools: list[BaseTool], warnings: list[dict], close())`（close 幂等：断开全部会话 + runner.close；tools 名单已按 `existing_names` 去重）
- Produces: 传输分发（client.py 内部，`transport_factories` 可注入替换用于测试）——`stdio_client(command, args, env=env_json 原样透传)` / `sse_client(url, headers)` / `streamablehttp_client(url, headers)`；默认 factories = `{"stdio": mcp.client.stdio.stdio_client, "sse": mcp.client.sse.sse_client, "streamable_http": mcp.client.streamable_http.streamablehttp_client}`
- Produces: `client.call_tool(session, name, args: dict) -> str`（结果 content blocks 的文本 join `"\n"`）
- Produces: `adapter.sanitize_server_name(name, fallback_id) -> str`、`adapter.jsonschema_to_model(tool_name, schema: dict) -> type[BaseModel]`（properties 类型映射 string→str / integer→int / number→float / boolean→bool / array→list / object→dict / 其他或缺失→str；required → 必填，其余默认 None；无 properties → 空模型）、`adapter.wrap_tool(server_name, server_id, mcp_tool, session, runner) -> BaseTool`（`StructuredTool(name=f"mcp_{sanitize}_{mcp_tool.name}", description=mcp_tool.description or "", args_schema=jsonschema_to_model(...), func=lambda **kw: runner.run(call_tool(session, name, kw)))`）

- [ ] Step 0：安装依赖——`pip install -e ".[dev]" -i https://pypi.tuna.tsinghua.edu.cn/simple/`，然后 `python -c "from mcp import ClientSession; from mcp.client.stdio import stdio_client"` 验证
- [ ] Step 1（开发者）：实现 runner / adapter / client
- [ ] Step 2（助手）：`tests/test_mcp_client.py`——
  - `test_runner_runs_coroutines_from_foreign_thread`：线程池线程里 `runner.run(异步加法)` 结果正确；close 后 run → RuntimeError（RF#1）
  - `test_jsonschema_types_and_required`：六种类型映射 + 缺必填参数 → ValidationError（pytest.raises）
  - `test_jsonschema_edge_shapes`：`{}` 无 properties → 空模型；未知 type → str 兜底；schema=None → 空模型（RF#4）
  - `test_existing_names_collision_skipped`：existing_names 含冲突名 → 该工具不在 bundle.tools，warnings 有记录（RF#3）
  - `test_stdio_env_passthrough_verbatim`：fake transport factory 断言收到的 `env` 与 DB 值逐键相等（不合并 os.environ、不截断）（全局约束）
  - `test_in_memory_echo_tool_invokes`：FastMCP 定义 `echo(text: str) -> str`，SDK in-memory session（`mcp.shared.memory`；若安装版本无此 API，回退 `stdio_client` + `tests/fixtures/echo_server.py` 以 `sys.executable` 拉起——实现时择一，先验证再写死）→ `open_bundle` 包装的工具 `.invoke({"text": "hi"})` 返回含 "hi"（经 LoopRunner 真实桥接）
  - `test_broken_transport_produces_warning`：两个 server——factory 对 A 抛异常、B 正常 → A 不在 tools 且 warnings 含 A、B 的工具在 bundle.tools（RF#2）
- [ ] Step 3：全绿
- [ ] Step 4（开发者）：`git commit -m "feat(mcp): transport clients and tool adapter"`

---

### Task 3: agent_service 合流 + mcp_warning 事件

**Files:**
- Modify: `app/agent/agent_service.py`
- Test: `tests/test_agent_service.py`（助手追加）

**Interfaces:**
- Consumes: `client.open_bundle`（Task 2）；`stream_agent_events` 现有签名不变
- Produces: agent / agent_with_kb 模式下——user 落库后 `open_bundle(session, LoopRunner(...), existing_names=内置+检索工具名)`；`bundle.warnings` 逐条在**首个其它事件之前** `yield {"type": "mcp_warning", "server": w["server"], "detail": w["detail"]}`；`bundle.tools` 追加进工具集；**finally `bundle.close()`**（GeneratorExit 兜底）
- rag 模式不建 bundle（零 MCP 开销）
- 测试注入点：agent_service 顶部 `from app.mcp.client import open_bundle`，测试 `monkeypatch.setattr(agent_service, "open_bundle", fake)`（FakeBundle 记录 close 次数）

- [ ] Step 1（开发者）：实现合流 + 事件 + finally 关闭
- [ ] Step 2（助手）：`tests/test_agent_service.py` 追加——
  - `test_mcp_tools_merged_and_warning_first`：fake bundle（1 工具 `mcp_demo_echo` + 1 warning）→ 事件序列 mcp_warning 在 tool_call 之前；模型脚本调 `mcp_demo_echo` → tool_call/tool_result 正常；落库 `tool_calls_json` 含该工具
  - `test_bundle_closed_on_generator_exit`：消费两个事件后 `gen.close()` 模拟断连 → `fake.closed == 1`（RF#5）
  - `test_rag_mode_never_opens_bundle`：monkeypatch 的 fake 断言未被调用
  - `test_mcp_warning_event_shape`：SSE 事件 data 含 `server` 与 `detail` 键
- [ ] Step 3：全绿
- [ ] Step 4（开发者）：`git commit -m "feat(agent): merge mcp tools with skip-and-warn semantics"`

---

### Task 4: README M5 章节 + 全量回归

**Files:**
- Modify: `README.md`

- [ ] Step 1（助手）：全量回归
- [ ] Step 2（开发者/助手协作）：README——里程碑行 M5 完成、MCP 章节（CRUD curl 示例、三传输与字段说明、`mcp_warning` 事件行、命名规则、请求级生命周期、依赖说明）
- [ ] Step 3（开发者）：`git commit -m "docs: m5 mcp module"`

---

## 验收口径

1. 全量测试绿（预计 ≥135 个用例）
2. 真实验收：登记一个真实 stdio MCP server（如 `npx @modelcontextprotocol/server-filesystem`，需本机 Node 环境）→ `agent_with_kb` 提问触发其工具 → SSE 可见 `tool_call` / `tool_result`；故意把 `command` 填错 → 流中只见 `mcp_warning`，对话照常完成
