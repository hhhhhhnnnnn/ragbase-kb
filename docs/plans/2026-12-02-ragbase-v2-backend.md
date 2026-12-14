# v2.0 后端重建 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans (本会话既定模式) 逐任务实施。步骤用 checkbox 跟踪。

**Goal:** 以 LangGraph 原生重建后端，恢复 v1 全部产品能力并获得会话记忆；前端零改动。

**Architecture:** FastAPI 薄壳（security/users/scope 移植）+ 自建 StateGraph（agent/tools/检索节点，config 透传硬约束）+ SqliteSaver（thread_id=conversation.id，轮内状态）× SQLAlchemy（唯一真相源）。SSE 经 astream_events 映射协议事件。

**Tech Stack:** langgraph（已装 1.2.22）/langchain 1.4.10/langchain-openai；SQLAlchemy+alembic（延续 v1 链）；bcrypt/PyJWT。

**Spec:** docs/specs/2026-12-02-v2-backend-design.md（含 Builder 裁定 4 条=行为权威）

## Global Constraints

- 无 commit（用户已改自主提交模式：本轮用户明示提交推送由我执行——**此例外仅限本轮已完成推送**；后续恢复"用户提交"）。
- Spike 硬约束：config 透传；SqliteSaver 手动构造；chunk.text 提取；协议事件集不含审批事件。
- v1 alembic 链延续；数据原地保留；压缩永不删 message 行。
- 三模式矩阵按 spec 裁定 1 逐格实现。
- 参考实现：`git show master:app/...`（security/scope/api 路由/services/ingest/mcp 全套可移植）。

## Review Focus

1. 三模式矩阵逐格测试（rag 无工具边/agent_with_kb kb_search 工具/refs 语义）。
2. SSE 协议事件兼容性（前端零改动的验收标准：delta/tool_call/tool_result/refs/no_hit/error/done 全在）。
3. config 透传回归（丢 config = 无流式事件，spike 坑 #1）。
4. 会话记忆：同会话多轮上文 + 压缩不删行 + 删会话尽力清检查点。
5. 鉴权隔离矩阵重跑（M9 test_scoping 等价物）。

---

### Task V2-1 骨架（FastAPI+DB+鉴权移植+health+web 挂载）
Files: app/(main/core/security/api[auth,users]/db/models/cli) tests/ pyproject; 从 master 移植 security.py/cli.py/api/auth.py/api/users.py/scope.py（对象化接口保留）；models 按本版表结构（含 conversation.summary）；新增 alembic revision 加 summary 列；config.py/config.example.yaml（+jwt_secret/expire/approval_tools）；pytest 骨架（conftest admin override + test_auth/users/cli 从 master 移植）。验收：pytest 全绿 + /health + 登录 401/200 矩阵。

### Task V2-2 LangGraph 对话（核心）
Files: app/agent/graph.py（StateGraph：agent/tools 节点 + 条件路由 + config 透传）、app/services/agent_v2.py（模式装配：rag 检索前置无工具/agent_with_kb 绑 web_search+kb_search/agent 绑内置工具；message 表装配历史窗口）、app/api/chat.py（astream_events→SSE 映射：on_chat_model_stream→delta、on_tool_start→tool_call、on_tool_end→tool_result、异常→error、结束→done+落库）、SqliteSaver(data/checkpoints.db, thread_id=conversation.id)。RED：test_graph.py（三模式矩阵 Review Focus#1 + config 透传回归#3）+ test_chat_sse.py（事件序列兼容#2）。验收：前端零改动跑通对话。

### Task V2-3 KB 能力
Files: 移植 kb_service(对象化)/ingest_service/embedder/vectorstore/loaders/splitter + kb/files 路由（resolve_kb 归属裁决）+ rag 检索节点接真检索。RED：test_kb/files/retrieval 从 master 移植改造。

### Task V2-4 MCP
Files: 移植 mcp 包（runner/client/adapter）+ mcp_service/路由（admin 托管语义）+ agent 工具注册表合流。RED：test_mcp_client/mcp_api。

### Task V2-5 会话记忆压缩
Files: conversation.summary 列迁移；压缩节点（消息 token 估算超阈值 → 摘要写 summary 列，注入 system；永不删行）；删会话尽力 delete_thread。RED：test_memory.py（多轮上文/压缩不删行/删会话清理）。

### Task V2-6 收尾
README/check.ps1 恢复/多用户隔离矩阵实机验收/终审（fresh reviewer）+ 修复通道。
