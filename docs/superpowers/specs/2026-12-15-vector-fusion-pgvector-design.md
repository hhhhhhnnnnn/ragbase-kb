# 设计：向量层协议化 + pgvector 后端 + 全库融合检索（P2）

> 状态：设计稿，builder check 五问已裁定并入（§5.2/§5.5/§5.8）；pgvector 扩展本机已装（vector 1.0.0 / PG 18.7）。待用户批准。
> 日期：2026-12-15。基线：P1 批次（异步摄取 + 会话绑定，未 commit 的当前工作树）。

## 1. 意图与背景

当前"知识库问答"（rag）模式要求会话**手动绑定单个知识库**，未绑定直接拒绝服务（run_error）。用户反馈两点：库多时每次手动绑库不便利；不符合主流 agent 的知识库操作模式。已确认的使用预期：**一个用户拥有多个库、可增减；一次提问（如"部署项目的详细过程"）需要跨库取材**（MySQL 部署库 + Redis 部署库）。

主流形态参照：Dify/Coze 在应用编排层配多库融合检索；ChatGPT/Claude Projects 用空间继承；agentic RAG 把检索工具化。结合 ragbase 规模，选定：**全库融合检索为默认形态，检索层协议化并引入 pgvector 后端，`agent_with_kb` 模式退役**（其"模型自主检索"价值被融合检索覆盖，且其工具骨架 `make_kb_search_tool` 保留供将来库规模扩大后再启用 agentic 路由）。

## 2. 目标 / 非目标 / 反目标

**目标**
1. rag 模式不再要求绑库：默认检索该用户名下**全部**知识库，跨库取材，引用带库名。
2. 手动绑定降级为「锁定检索范围」：绑定了 → 只检索该库（现有 UI 保留，改文案语义）。
3. 向量层协议化：`VectorStore` 协议 + FAISS 后端（默认，测试/本地）+ **pgvector 后端**（产品），settings 一键切换。
4. `agent_with_kb` 模式退役：模式选择器两 items（知识库问答 / 通用智能体）；旧请求 mode 平滑映射。
5. 现有数据可迁移：FAISS 索引 → pgvector 的迁移脚本，幂等、可校验。

**非目标**
- 不做 LLM 路由选库（方案 B 留作库规模扩大后的增强；`kb_search_tool.py` 代码保留不挂载）。
- 不做多租户共享库/权限分级（沿用现有 per-user scope）。
- 不引入独立向量库服务（Qdrant/Milvus）。

**反目标**
- 检索分数语义改变导致前端展示/已有引用不可解释——**保持 L2 距离语义**（越小越好，`similarityPct = 100/(1+d)` 不动）。
- 检索层改动破坏 P1 的异步摄取与 409 并发防护。

## 3. 约束

- 测试数据库是 sqlite（conftest）——pgvector 后端在 sqlite 上不存在 → **测试默认走 FAISS 后端**；pgvector 用独立集成测试连真实 PG（本地 5432 已有，`ragbase` 库），无 PG 时 skip。
- 智谱 embedding-2 = 1024 维；全库共享同一 embedding 模型（部署级单模型，设计 §10-3），跨库距离可比——这是融合排序成立的前提。
- FAISS 的 `index.faiss` 与 PG `kb_chunk` 双写现状：pgvector 后端天然消除该双写原子缺口。
- refs 落库结构向后兼容：新增 `kb_name` 字段，旧数据无此字段时前端容错。

## 4. 方案（已选定，记录取舍）

- **A. 全库融合检索**：query 嵌入一次，各库并行检索，L2 距离统一合并排序取 top_k。零路由错误、零额外 token、跨库天然成立。**选定**。
- **B. LLM 路由选库**（每轮注入工具定义 + 路由往返，库多时值回票价）：**推迟**，`kb_search_tool.py` 保留为将来骨架。
- **C. A 先行 + B 后续叠加**：本批次 = A + 协议化 + pgvector（用户拍板合并成一批）；"融合检索替代 agent_with_kb 模式"由用户明确（agent_with_kb 的自主检索语义被融合检索覆盖）。

## 5. 架构

### 5.1 VectorStore 协议（`app/rag/vectorstore.py`）

```python
class VectorStore(Protocol):
    def add(self, items: list[tuple[int, list[float]]]) -> None: ...
    def search(self, query: list[float], top_k: int = 5,
               score_threshold: float | None = None) -> list[tuple[int, float]]: ...
    def remove_ids(self, ids: list[int]) -> None: ...
    def reset(self) -> None: ...          # 丢弃该库全部向量
    def save(self) -> None: ...           # pgvector 后端 no-op（自动持久化）
```

- `FaissVectorStore` 实现协议（现状代码，签名已吻合）；`DimensionMismatch` 保留（FAISS 抛；pgvector 由列约束保证）。
- `app/api/deps.get_store_factory` 按 `settings.vector_backend` 分发：`"faiss"`（默认）→ 目录工厂（现状）；`"pgvector"` → `PgVectorStore(kb_id, engine)` 工厂。

### 5.2 pgvector 后端

- **Alembic 迁移**（新 revision）：`kb_vectors` 表——`chunk_id`（PK，**不设 FK，软关联**，见下）、`kb_id`（FK→`kb.id`，索引）、`embedding vector(1024)`（维度取 `settings.embedding_dim`，默认 1024）；HNSW 索引 `(embedding vector_l2_ops)`。迁移前置：`CREATE EXTENSION IF NOT EXISTS vector`（PG only；sqlite 测试库不跑该迁移，见 §7.1）。
- **事务边界（builder check Q1 裁定）**：向量写入用独立连接，与调用方 SQLAlchemy 事务解耦；`chunk_id` 不设 FK。一致性由三层保证：① 检索回表 join 天然过滤幽灵 id（`retrieval_service` 既有行为，FAISS 时代同款竞态）；② 摄取失败补偿沿用 `ingest_file` except 分支的 `store.remove_ids(ids)`（向量先落库、chunk 行回滚 → 补偿删向量）；③ KB 删除时显式清向量。**KB 删除清向量（builder check Q1 复核修正）**：核实 `delete_kb_obj` 已删 `vectorstores_dir`/`uploads_dir` 目录（FAISS 后端已被覆盖）；pgvector 后端下目录删除无效——`delete_kb_obj` 统一增加 `store_factory(kb.id).reset()` 调用（FAISS 后端 reset 删索引文件、目录删除保持现状；pgvector 后端删 `kb_vectors` 行）。
- **分数语义（builder check Q2 裁定）**：FAISS `IndexFlatL2` 返回**平方 L2**，pgvector `<->` 返回欧氏距离——排序等价但数值不同，会改变阈值与前端 `similarityPct` 数值。裁定：`PgVectorStore.search` 返回 `score = POWER(dist, 2)` 平方化，全链路数值语义与现状完全一致（LIMIT 内少量行，成本可忽略）。
- **`PgVectorStore(kb_id, engine)`**：`add` = 批量 upsert（`ON CONFLICT (chunk_id) DO UPDATE`）；`search` = `SELECT chunk_id, POWER(embedding <-> :vec, 2) AS score FROM kb_vectors WHERE kb_id = :kb ORDER BY embedding <-> :vec LIMIT :k`；`remove_ids` = `DELETE ... WHERE chunk_id IN`；`reset` = `DELETE WHERE kb_id`；`save` = no-op。
- **换嵌入模型**：显式运维动作 = alembic 迁移改列维度（alter type vector(N)）+ 全库 rebuild（复用现有 `rebuild_kb` 的 `store.reset()` 语义）。
- **扩展安装前置（builder check Q3 裁定；已安装 ✓）**：`CREATE EXTENSION vector` 需超级用户——一次性引导步骤：docker 部署用 `pgvector/pgvector` 镜像；Windows 本机按预编译包安装（已完成：vector 1.0.0 / PG 18.7，来源 `pgvector_pgsql_windows` releases，扩展创建 + 冒烟验证通过，应用账号可用）。集成测试：扩展缺失时 `pytest.skip`（其他环境仍不阻塞 CI）。
- 依赖：`pgvector` python 包；docker/README 补扩展安装指引与 `vector_backend` 说明。

### 5.3 融合检索（`app/services/retrieval_service.py`）

```python
def search_multi(session, kbs: list[KB], query, *, embedder, store_factory,
                 top_k=None, score_threshold=None) -> list[RetrievedChunk]
```

- `embed_query` **一次**；逐库 `store.search(vec, top_k)`（每库候选 = top_k，召回优先）；合并按 score（L2）升序 → 全局 score_threshold 过滤 → 截断全局 top_k。
- 一次回表：命中 chunk_id 全量 `IN` 查询 join `KBFile` + `KB`（带 `kb.name`）；幽灵 id 跳过（沿用现状）。
- `RetrievedChunk` 加 `kb_id: int`、`kb_name: str`；`to_refs()` 输出加 `kb_name`（向后兼容：旧 refs 无此字段）。
- 现有单库 `search()` 保留为 `search_multi(kbs=[kb])` 的薄包装（kb_search_tool 将来复用）。

### 5.4 rag 模式改造（`app/api/chat.py` / `app/aiui/gateway.py`）

- 检索闭包改造：`kb = conv 绑定库`；绑定存在 → 单库锁定检索；**不存在 → `scope.list_kbs(session, user)` 全库融合检索**（用户名下全部库，含托管库按现有 scope 语义）。
- 删除 gateway 的 run_error「未绑定知识库，无法检索」拒绝分支（`gateway.py:242` 附近）。
- 用户无任何库时：检索返回空 → 走既有 no_hit 提示路径（文案引导先建库），不再拒绝。

### 5.5 `agent_with_kb` 模式退役

- `AGENTS` manifest 删第三项 → 两模式（知识库问答 / 通用智能体）；前端模式选择器 manifest 驱动自动收敛。
- **兼容映射（builder check Q4 裁定）**：① 显式 `mode=agent_with_kb` → 服务端按 rag 处理（200，不 422）；② `ChatIn.mode` **默认值改为 `rag`**（现状默认 agent_with_kb，`app/api/schemas.py:102`）——退役后新主力即 rag，未传 mode 的旧客户端获得融合检索而非通用 agent；③ React 页默认选中模式跟随 manifest 第一项（知识库问答）；④ `/run` 未知 agent 名仍按现状落通用智能体（`gateway._agent_mode` 不变）。
- `chat.py` 的 agent_with_kb 分支、`make_kb_search_tool` 挂载、`_resume_response` 的 agent_with_kb 专用路径移除；`hits_out` 快照逻辑收敛到 rag 分支。`kb_search_tool.py` 文件保留（将来 agentic 路由复用），模块 docstring 注明当前未挂载。
- 断点恢复（AsyncPostgresSaver checkpoint）：历史 agent_with_kb 会话的 resume 请求 → 同样映射 rag（图结构不同则 resume 直接按新图重入，builder 验证 checkpoint 兼容性；必要时检测旧图 thread 并提示用户开新会话）。

### 5.8 后端切换 runbook（builder check Q5 裁定）

- **迁移窗口**：`migrate_faiss_to_pgvector.py` 在**无活跃摄取**时运行（复用 P1 摄取注册表检查——脚本启动时校验注册表为空，否则拒绝）；支持停机窗口内运行，也可在线运行（幂等 upsert + 重跑安全），但前置条件是注册表空闲。
- **fast-fail 守卫**：`vector_backend=pgvector` 时启动检查 `kb_vectors` 表存在（alembic 已 upgrade），缺失 → 启动失败并给出明确指引（先迁移）；不做静默空结果。
- **灰度顺序**：① 部署含 pgvector 的新版本（仍 faiss 后端）→ ② alembic upgrade（建表）→ ③ 停写窗口跑迁移脚本 + 计数校验 → ④ 配置切 `vector_backend=pgvector` 重启 → ⑤ 抽查检索命中与分数量级（对照迁移脚本输出）。

### 5.6 前端

- 引用来源（Sources）：`refs` 带 `kb_name` → 显示「库名 · 文件名」（无 kb_name 的旧引用原样显示文件名）。
- 绑定 UI 语义：Modal/Pill 文案「绑定知识库」→「锁定检索范围」；Modal 描述改为「锁定后知识库问答只检索此库；不锁定则检索你的全部知识库」。
- 知识库页/文件列表不受影响（P1 轮询保留）。

### 5.7 数据迁移

- `scripts/migrate_faiss_to_pgvector.py`：遍历 `vectorstores_dir/{kb_id}/index.faiss` → 读全部 (id, vec) → 批量写 `kb_vectors`；`--dry-run` 打印计数；完成后按 `kb_chunk` 行数校验每库计数一致；幂等（upsert）。
- 迁移前提：`settings.vector_backend=pgvector` + alembic 已 upgrade。

## 6. 测试面

- **协议/FAISS**：现有全部向量/摄取/检索测试保留（默认后端不变，sqlite 测试零迁移）。
- **pgvector 集成**（独立文件，连本地 PG，无 PG 时 `pytest.skip`）：add/search/remove/reset、L2 排序语义、kb 隔离、维度约束、与 chunk 行级联删除。
- **search_multi**：FakeEmbedder 多库合并、距离排序、threshold、top_k 截断、幽灵跳过、kb_name 带出。
- **rag 模式**：不绑库 → 多库命中且 refs 带 kb_name；绑库 → 单库；`mode=agent_with_kb` 请求 → rag 行为；无库用户 → no_hit 提示。
- **前端**：Sources 库名显示；模式选择器两 items；绑定文案「锁定检索范围」；既有 P1 测试全保留。
- **E2E 更新**（p1_e2e.py → p2_e2e.py）：跨库提问（两库各一文件，一次提问命中两库）+ 迁移脚本 dry-run + mode 映射。

## 7. 留给 builder 的决策点（builder check 后已收敛）

builder check 五问全部裁定完毕（Q1 事务边界→§5.2；Q2 平方 L2→§5.2；Q3 扩展安装→§5.2；Q4 默认模式→§5.5；Q5 切换 runbook→§5.8）。剩余为纯实现细节，builder 自行定夺：

1. alembic 对 sqlite 测试库的处理：`CREATE EXTENSION`/vector 类型仅 PG——迁移内守卫（`isinstance(engine.dialect, postgresql.dialect)` 才执行 vector DDL）或 env.py 分支；确认 sqlite 测试路径不被 vector 列破坏。
2. `kb_vectors.embedding` 固定维度列与 `settings.embedding_dim` 的同步方式（建表参数化 vs 硬编码 1024 + 文档注明换模型需 alter）。
3. `PgVectorStore` 的引擎管理（复用 `get_engine()` 缓存引擎 vs 独立连接池——倾向复用）。
4. `RetrievedChunk` 加字段后的下游逐一核对（refs、SSE refs 帧、落库 refs_json、前端 refs 映射、Sources 展示）。
5. 历史 agent_with_kb checkpoint thread 的 resume 验证方式。

## 8. 里程碑（供计划拆分参考）

1. 协议抽象 + FAISS 适配器重构（零行为变化，全量测试保护）
2. pgvector 后端 + alembic + 集成测试
3. search_multi 融合检索 + rag 模式改造 + agent_with_kb 退役
4. 前端（Sources 库名 / 锁定语义 / 模式两项）
5. 迁移脚本 + E2E + 文档（README/compose）
