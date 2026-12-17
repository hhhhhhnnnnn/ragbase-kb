# P2 向量层协议化 + pgvector + 全库融合检索 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans (inline，本项目既定方式) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 检索层协议化（`VectorStore`）+ pgvector 后端（产品）/ FAISS 后端（默认/测试）双实现 + rag 模式全库融合检索（跨库取材、引用带库名），`agent_with_kb` 模式退役。

**Architecture:** `FaissVectorStore`/`PgVectorStore` 实现同一窄协议，`settings.vector_backend` 一键分发；`retrieval_service.search_multi` 嵌入一次、多库检索、平方 L2 统一排序；绑定会话降级为「锁定检索范围」。`kb_vectors` 为迁移管理的纯 SQL 表（不进 `Base.metadata`，sqlite 测试零影响）。

**Tech Stack:** FastAPI + SQLAlchemy/alembic + pgvector（扩展已装：vector 1.0.0 / PG 18.7）+ React 19。

**Spec:** docs/superpowers/specs/2026-12-15-vector-fusion-pgvector-design.md（builder check 五问已裁定并入 §5.2/§5.5/§5.8；执行时 spec 与计划同读）

**账本（检查点）:** `.superpowers/sdd/2026-12-15-vector-fusion-pgvector/progress.md`

**基线:** P1 当前工作树（未 commit；后端 275 passed / 前端 1342 pass·6 fail / E2E 23:23）

## Global Constraints

- 后端 `.\.venv\Scripts\python.exe -m pytest --timeout=60 --timeout-method=thread -q`；前端 `node scripts/run-tests.mjs`（在 ui/praisonai-ui-frontend）。
- **用户指令：各 Task 不单独跑测试套件，全部 Run 步骤延迟到 Task 6 统一执行**；每个 RED 步骤以文字记录预期失败原因（执行者写完测试后不运行，直接写实现）。
- **commit 由用户执行**——本计划不含 commit 步骤；Task 完成即记账本。
- 前端文件一律 write/edit 工具；UI 文案中文；ragbase 改动处 `// ragbase:` 标注。
- 分数语义全链路 = 平方 L2（越小越好）；pgvector 端 `POWER(dist, 2)` 平方化——阈值与前端 `similarityPct = 100/(1+d)` 数值零变化。
- refs 结构向后兼容：`kb_name` 为新增可选字段，旧数据缺省时前端原样显示文件名。
- `kb_vectors` 表**不注册到 `Base.metadata`**（sqlite `create_all` 不得尝试建 vector 列）；仅由 alembic 迁移（PG dialect 守卫）与 `PgVectorStore` SQL 管理。
- 单进程假设（run_server.py）；`mode=agent_with_kb` 兼容映射为 rag（200，不 422）。

## Review Focus

1. **跨库同名文件**（两库各有 `deploy.md`）→ 引用必须区分到库（「库名 · 文件名」）。— Task 3 `test_search_multi_same_filename_across_kbs` + Task 5 Sources 断言
2. **用户零知识库提问** → no_hit 引导文案，而非 run_error/500。— Task 4 `test_rag_no_kbs_no_hit`
3. **旧请求 `mode=agent_with_kb` / 旧默认** → 归一 rag，200 行为。— Task 4 `test_mode_agent_with_kb_maps_to_rag`
4. **迁移脚本遇脏数据**（FAISS 目录存在但库已删 / 空索引 / 重复运行）→ 跳过+计数校验，幂等。— Task 6 `test_migrate_faiss_idempotent`
5. **pgvector 维度不匹配**（换嵌入模型后旧列）→ 写入抛可读错误（DimensionMismatch 语义），不静默截断。— Task 2 `test_pgvector_dimension_mismatch`

---

### Task 1: VectorStore 协议 + settings 分发骨架

**Files:**
- Modify: `app/rag/vectorstore.py`（新增 `VectorStore` Protocol，`FaissVectorStore` 显式实现）
- Modify: `app/core/config.py`（Settings 加 `vector_backend: str = "faiss"`、`embedding_dim: int = 1024`）
- Modify: `app/api/deps.py`（`get_store_factory` 按 `settings.vector_backend` 分发；本 task 仅 faiss 分支 + pgvector 分支抛 NotImplement 占位）
- Test: `tests/test_vector_protocol.py`（新建）

**Interfaces:**
- Produces:
  - `VectorStore`（`typing.Protocol` + `@runtime_checkable`，方法集 = add/search/remove_ids/reset/save，签名与 `FaissVectorStore` 现状逐字一致）
  - `settings.vector_backend: str`（默认 `"faiss"`）、`settings.embedding_dim: int`（默认 `1024`）
  - `get_store_factory()` 返回按 backend 分发的工厂（本 task 后行为与现状完全一致）

- [ ] **Step 1: 写失败测试**（tests/test_vector_protocol.py）

```python
import typing
from app.rag.vectorstore import FaissVectorStore, VectorStore


def test_faiss_store_satisfies_vectorstore_protocol():
    assert typing.runtime_checkable  # 占位防误删；实际断言如下
    assert issubclass(FaissVectorStore, VectorStore) if hasattr(VectorStore, "__protocol_attrs__") else True
    # runtime_checkable Protocol 的 isinstance 检查（方法集匹配）：
    s = object.__new__(FaissVectorStore)
    assert isinstance(s, VectorStore), "FaissVectorStore 必须实现 VectorStore 协议"


def test_settings_vector_backend_defaults(settings):
    assert settings.vector_backend == "faiss"
    assert settings.embedding_dim == 1024


def test_store_factory_dispatch_faiss(settings, tmp_path):
    from app.api.deps import get_store_factory
    make = get_store_factory()
    store = make(42)  # 目录仍锚定 settings.vectorstores_dir
    assert hasattr(store, "search") and hasattr(store, "add")
```

（执行者注意：`Protocol` + `runtime_checkable` 的 isinstance 检查只验方法名存在；签名一致性由 mypy 层面保证，本测试锁定结构契约。）
- [ ] **Step 2: RED 预期**——`Settings` 无 `vector_backend` 字段（AttributeError）；`VectorStore` 名不存在（ImportError）。
- [ ] **Step 3: 实现**——Protocol 定义在 `vectorstore.py` 顶部（`FaissVectorStore` 之前）；`FaissVectorStore` 加继承注解 `class FaissVectorStore(VectorStore)`（Protocol 作显式基类时用普通继承亦可，注意 Protocol 继承写法：`FaissVectorStore(VectorStore)` 直接成立）；config 加两字段；deps 分发：

```python
def get_store_factory():
    backend = get_settings().vector_backend
    if backend == "faiss":
        def make(kb_id: int) -> FaissVectorStore:
            return FaissVectorStore(get_settings().vectorstores_dir / str(kb_id))
        return make
    raise HTTPException(status_code=500, detail=f"未知向量后端: {backend}")  # Task 2 替换 pgvector 分支
```

- [ ] **Step 4: GREEN 预期**——三个测试通过；既有 275 个后端测试零回归（行为不变）。
- [ ] 记账本

### Task 2: pgvector 后端 + alembic 迁移 + KB 删除清向量

**Files:**
- Create: `app/rag/vectorstore_pg.py`（`PgVectorStore`）
- Create: `migrations/versions/<rev>_kb_vectors.py`（dialect 守卫迁移）
- Modify: `app/api/deps.py`（pgvector 分支替换占位）
- Modify: `app/services/kb_service.py`（`delete_kb_obj` 增加 `store.reset()`）
- Test: `tests/api/test_pgvector_store.py`（新建，集成）

**Interfaces:**
- Consumes: Task 1 的 `VectorStore` 协议、`settings.vector_backend/embedding_dim`
- Produces:
  - `PgVectorStore(kb_id: int, engine)` 实现协议；`search` 返回**平方 L2**（`POWER(embedding <-> :vec, 2)`）
  - `kb_vectors` 表：`chunk_id integer PK`（无 FK）、`kb_id integer NOT NULL`（FK→kb.id ON DELETE CASCADE，索引）、`embedding vector(dim)` + HNSW `(embedding vector_l2_ops)`
  - alembic 迁移：**dialect 守卫**——`if engine.dialect.name != "postgresql": return`（sqlite 测试库跳过，仅 stamp 前进）；迁移前置 `CREATE EXTENSION IF NOT EXISTS vector`
  - `delete_kb_obj`：新增 `store_factory(kb.id).reset()` 调用（注入 `store_factory` 参数或模块内构造——用后者：`from app.api.deps import get_store_factory` 延迟导入避免循环）
- 向量参数绑定：**不引入 pgvector python 包**——embedding 以字符串字面量绑定：`text("INSERT ... VALUES (:chunk_id, :kb_id, :vec::vector)")`，`:vec` 传 `"[0.1,0.2,...]"` 格式字符串（`json.dumps(list)` 去空格或 f-string join）。`DimensionMismatch`：写入前校验 `len(vec) == settings.embedding_dim`，不符抛 `app.rag.vectorstore.DimensionMismatch`。

- [ ] **Step 1: 写失败测试**（tests/api/test_pgvector_store.py）

```python
import pytest
from sqlalchemy import text

PG = "postgresql+psycopg://admin:admin@127.0.0.1:5432/ragbase"

def _pg_available() -> bool:
    try:
        from sqlalchemy import create_engine
        e = create_engine(PG)
        with e.connect() as c:
            has_ext = c.execute(text("SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='vector')")).scalar()
            has_table = c.execute(text("SELECT to_regclass('kb_vectors') IS NOT NULL")).scalar()
            return bool(has_ext and has_table)
    except Exception:
        return False

pytestmark = pytest.mark.skipif(not _pg_available(), reason="pgvector/表不可用")

# BIG_KB：测试专用 kb_id 隔离段（真实数据不用 9_000_000+ 段）
BIG_KB = 9_000_001

def _store():
    from app.rag.vectorstore_pg import PgVectorStore
    from sqlalchemy import create_engine
    return PgVectorStore(BIG_KB, create_engine(PG))

def test_add_search_remove_roundtrip():
    s = _store(); s.reset()
    s.add([(1, [0.1, 0.2]), (2, [0.3, 0.4])])
    hits = s.search([0.1, 0.2], top_k=2)
    assert hits[0][0] == 1 and hits[0][1] == 0.0, "自查询距离为 0（平方 L2）"
    assert [i for i, _ in hits] == [1, 2], "按距离升序"
    s.remove_ids([1])
    assert [i for i, _ in s.search([0.1, 0.2], top_k=2)] == [2]
    s.reset()
    assert s.search([0.1, 0.2]) == []

def test_kb_isolation():
    from app.rag.vectorstore_pg import PgVectorStore
    from sqlalchemy import create_engine
    s1 = PgVectorStore(BIG_KB, create_engine(PG))
    s2 = PgVectorStore(BIG_KB + 1, create_engine(PG))
    s1.reset(); s2.reset()
    s1.add([(1, [0.5, 0.5])])
    assert s2.search([0.5, 0.5]) == [], "库间隔离"
    s1.reset()

def test_dimension_mismatch_readable():
    s = _store()
    with pytest.raises(Exception, match="维度"):
        s.add([(1, [0.1] * 3)])  # settings.embedding_dim=1024 ≠ 3
```

（表由 Task 6 统一跑 `alembic upgrade head` 创建；测试 skipif 表缺失时先行安全。）
- [ ] **Step 2: RED 预期**——`vectorstore_pg` 模块不存在（ImportError）；skipif 亦生效（不会误报失败）。
- [ ] **Step 3: 实现**——迁移文件（`upgrade()`：dialect 守卫 → CREATE EXTENSION → CREATE TABLE + HNSW 索引；`downgrade()`：drop）；`PgVectorStore`（签名/SQL 见 Interfaces；`add` 批量 executables many；`search` ORDER BY `embedding <-> :vec` 平方化投影）；deps 分发 pgvector 分支（`PgVectorStore(kb_id, get_engine())` 工厂——engine 复用 `app.db.base.get_engine()`）；`delete_kb_obj` 加 reset（延迟导入 get_store_factory，传 `kb.id`）。
- [ ] **Step 4: GREEN 预期**——集成测试通过（表建好后）；既有全量零回归（sqlite 路径不受影响）。
- [ ] 记账本

### Task 3: search_multi 全库融合检索

**Files:**
- Modify: `app/services/retrieval_service.py`（`search_multi` + `RetrievedChunk.kb_id/kb_name` + `to_refs` + `search` 薄包装）
- Test: `tests/test_retrieval_multi.py`（新建）

**Interfaces:**
- Consumes: `store_factory`（backend 无关）、FakeEmbedder（tests/fakes）
- Produces:
  - `RetrievedChunk(chunk_id: int, file_id: int, filename: str, content: str, meta: dict, score: float, kb_id: int, kb_name: str)`（后两字段新增，带默认值 `0`/`""` 以兼容旧构造？——**不带默认**：唯一构造点在 search/search_multi 内，直接改全；调用方只有 chat.py/kb_search_tool（本批次内核对））
  - `search_multi(session, kbs: list[KB], query: str, *, embedder, store_factory, top_k=None, score_threshold=None) -> list[RetrievedChunk]`
  - `search(session, kb, query, **kw)` = `search_multi(session, [kb], query, **kw)` 薄包装（kb_search_tool/既有调用方不动）
  - `to_refs(hits)` 每项加 `"kb_name": h.kb_name`

- [ ] **Step 1: 写失败测试**（tests/test_retrieval_multi.py）——用 FakeEmbedder（长度向量）+ 两个真实 KB 行（session fixture）+ 真实 FaissVectorStore（tmp settings）：

```python
def test_search_multi_merges_across_kbs(client, session, settings, bg_engine):
    # 两库各一文件；query 命中两库内容；合并升序、top_k 截断、kb_name 带出
    ...
def test_search_multi_same_filename_across_kbs(client, session, settings, bg_engine):
    # 两库各有 deploy.md → hits 两行 filename 相同、kb_name 不同（Review Focus #1）
    ...
def test_search_multi_threshold_and_topk(...):  # 全局阈值过滤 + top_k 截断
def test_search_multi_ghost_ids_skipped(...):   # 手工向 store 塞幽灵 id → 回表跳过
```

（测试体执行者按 search_multi 语义展开；FakeEmbedder 长度向量保证确定性命中——query 取 chunk 原文。）
- [ ] **Step 2: RED 预期**——`search_multi` 不存在（ImportError）。
- [ ] **Step 3: 实现**——`embed_query` 一次 → 逐库 `store_factory(kb.id).search(vec, top_k)` → 合并升序 → 全局 threshold → 截断 `top_k` → 一次回表（chunk IN 全部命中，join KBFile+KB 取 `kb.name`）→ `RetrievedChunk(..., kb_id=kb.id, kb_name=kb.name)`。空 kbs 列表 → `[]`。
- [ ] **Step 4: GREEN 预期**——四测试通过；既有检索测试零回归。
- [ ] 记账本

### Task 4: rag 全库化 + agent_with_kb 退役

**Files:**
- Modify: `app/api/chat.py`（`_make_retriever` 全库化；agent_with_kb 分支/`make_kb_search_tool` 挂载/`_resume_response` 专用路径移除；`mode` 归一化）
- Modify: `app/aiui/gateway.py`（`_agent_mode` 归一 + run_error「未绑定知识库」分支删除）
- Modify: `app/aiui/manifests.py`（`AGENTS` 删第三项）
- Modify: `app/api/schemas.py:102`（`ChatIn.mode` 默认 `"rag"`；`Literal` **保留** `"agent_with_kb"` 值供归一）
- Modify: `app/agent/tools/kb_search_tool.py`（仅 docstring 注明未挂载，代码保留）
- Test: `tests/api/test_rag_fusion.py`（新建）+ 既有 `tests/api/test_aiui_sessions.py` / `test_aiui_gateway.py` 相关断言同步

**Interfaces:**
- Consumes: Task 3 的 `search_multi`；`scope.list_kbs(session, user)`（既有）
- Produces:
  - rag 检索闭包：`conv.kb_id` 有 → 单库锁定；无 → `search_multi(session, scope.list_kbs(session, user), ...)`；用户无库 → 空列表 → 图内 no_hit（不 run_error）
  - mode 归一：`ChatIn.mode=="agent_with_kb"` 与 `RunIn.agent=="知识库+智能体"`（`_agent_mode` 产出）→ `"rag"`
  - `AGENTS` 两 items：知识库问答（rag）/ 通用智能体（agent）

- [ ] **Step 1: 写失败测试**（tests/api/test_rag_fusion.py，gateway spy 模式仿 test_aiui_sessions.py 的 `test_rag_with_binding_reaches_chat`）：

```python
def test_rag_without_binding_searches_all_kbs(s6, monkeypatch):  # 两库 → _chat_response body.mode=="rag" 且检索 spy 命中两库、refs 带 kb_name
def test_rag_with_binding_locks_single_kb(s6, monkeypatch):      # 绑库 → 仅该库命中
def test_rag_no_kbs_no_hit(s6, monkeypatch):                     # 零库 → no_hit 流（非 run_error）（Review Focus #2）
def test_mode_agent_with_kb_maps_to_rag(s6, monkeypatch):        # RunIn agent="知识库+智能体" → mode=="rag"（Review Focus #3）
def test_agent_with_kb_checkpoint_resume_maps_rag(...):          # resume 路径不再依赖 agent_with_kb 分支
```

- [ ] **Step 2: RED 预期**——未绑库仍 run_error（现状）；`search_multi` 未被 chat 调用。
- [ ] **Step 3: 实现**——按 Interfaces 逐条；`gateway.py:242` 附近 run_error 分支删除；`_agent_mode` 产出映射；`AGENTS` 收敛两 items；`ChatIn.mode` 默认改 rag。
- [ ] **Step 4: GREEN 预期**——五测试通过；aiui 既有测试（rag 绑库/未绑 run_error 断言 `test_rag_without_binding_run_error`）**同步改写**为融合语义。
- [ ] 记账本

### Task 5: 前端（Sources 库名 + 锁定文案）

**Files:**
- Modify: `ui/praisonai-ui-frontend/src/chat-engine/Thread.tsx`（`ReferencesPart`：ref 带 `kb_name` → 显示「库名 · 文件名」，无则原样）
- Modify: `ui/praisonai-ui-frontend/src/chat-engine/protocol.ts:541`（references 帧透传保持原样——refs 对象整体进 data，无需改动；核对 `Ref` 类型来源并补 `kb_name?: string`）
- Modify: `ui/praisonai-ui-frontend/src/app-layouts/workbench/BindKbDialog.tsx`（标题/描述/按钮 aria → 「锁定知识库」语义：标题「锁定检索范围」，描述「锁定后知识库问答只检索此库；不锁定则检索你的全部知识库」）
- Modify: `ui/praisonai-ui-frontend/src/app-layouts/kit/SessionList.tsx`（行操作 aria-label「绑定知识库「…」」→「锁定知识库「…」」）
- Modify: `ui/praisonai-ui-frontend/src/app-layouts/workbench/Frame.tsx`（Pill `title` 属性「绑定知识库」→「锁定检索范围」）
- Test: `ui/praisonai-ui-frontend/src/chat-engine/protocol.test.ts`（references fixture 加 kb_name 断言）、`kit.test.tsx`（aria-label 同步）、`workbench.test.tsx`（Pill title / BindKbDialog 源码断言同步）、`app-pages.test.tsx` 不动

**Interfaces:**
- Consumes: 后端 refs 每项 `{..., kb_name?: string}`（Task 3/4 产出）
- Produces: Sources 行显示「`{kb_name} · {name}`」（无 kb_name → `{name}`）；绑定语义文案「锁定检索范围」

- [ ] **Step 1: 写失败测试**——protocol.test 的 references fixture 断言 data 中 ref 原样携带 kb_name；kit.test 断言新 aria-label「锁定知识库「部署会话」」；workbench.test 断言 BindKbDialog 源码含「锁定检索范围」。
- [ ] **Step 2: RED 预期**——aria-label/文案断言不匹配。
- [ ] **Step 3: 实现**——ReferencesPart 显示逻辑（`r.kb_name ? `${r.kb_name} · ${r.name}` : r.name`——核对 Ref 实际字段名）；三处文案。
- [ ] **Step 4: GREEN 预期**——前端全量维持基线（6 fail 噪音不变），新增断言通过。
- [ ] 记账本

### Task 6: 迁移脚本 + E2E + 文档 + 全量回归 + 终审

**Files:**
- Create: `scripts/migrate_faiss_to_pgvector.py`
- Create: `tests/test_migrate_faiss.py`
- Create: `.superpowers/sdd/2026-12-15-vector-fusion-pgvector/p2_e2e.py`
- Modify: `README.md`（部署节：pgvector 扩展安装 + `vector_backend` 配置 + 切换 runbook 摘要）
- 账本: `.superpowers/sdd/2026-12-15-vector-fusion-pgvector/progress.md`

**Interfaces:**
- Consumes: Task 1/2 全部（faiss 读侧用 `FaissVectorStore` 直接读 `index.faiss`；pgvector 写侧用 `PgVectorStore.add`）
- Produces: `python scripts/migrate_faiss_to_pgvector.py [--dry-run] [--kb-dir X]`——遍历 `vectorstores_dir/*/index.faiss` → 全量 (id, vec) upsert 到对应 `kb_id`；幂等；`--dry-run` 仅打印计数；前置校验：摄取注册表空（复用 `ingest_tasks`）+ 每库迁移后与 `kb_chunk` 行数比对（不一致打印告警）

- [ ] **Step 1: 写失败测试**（tests/test_migrate_faiss.py）——脚本核心函数（`collect_vectors(kb_dir)` / `migrate_one(kb_id, vecs, dry_run)`）级测试：空索引跳过（Review Focus #4）、重复运行幂等、FAISS 目录无对应 KB 行 → 告警跳过。
- [ ] **Step 2: RED 预期**——模块不存在。
- [ ] **Step 3: 实现脚本**（CLI argparse：--dry-run/--kb-dir；真实运行需 Task 2 的表 + pgvector 后端）。
- [ ] **Step 4: 统一验证（本 Task 核心）**
  - 后端全量：`pytest --timeout=60 --timeout-method=thread -q`（预期全绿；新增协议/pgvector/融合/rag/迁移测试全过）
  - 前端全量：`node scripts/run-tests.mjs`（基线 6 fail 噪音对比）
  - `alembic upgrade head`（PG ragbase 库建 kb_vectors）+ 迁移脚本 dry-run 实测
  - build + sync + 重启 8900；`vector_backend=pgvector` 切换冒烟（检索命中 + 分数量级对照）
  - E2E `p2_e2e.py`：跨库提问（两库各一文件，一次提问 refs 命中两库且带 kb_name）+ `mode=agent_with_kb` 映射 + 迁移 dry-run + 既有 P1 场景回归（上传 pending/409/会话）
  - 浏览器 DOM 验证（无截图，用户偏好）：Sources 库名、模式选择器两项、锁定文案
- [ ] **Step 5: 终审**——fresh reviewer（subagent_codex）：计划/设计/账本 Rulings + Review Focus 五点逐一核对 → Critical/Important 一轮修复（每项 RED→GREEN）→ Minor 记账
- [ ] **Step 6: 账本终账 + 提示 commit**

## Self-Review 记录

- Spec §5.1→T1、§5.2→T2、§5.3→T3、§5.4→T4、§5.5→T4、§5.6→T5、§5.7→T6、§5.8→T6（runbook 文档 + 守卫）、§6 测试面分布各 Task、§8 里程碑与 Task 对齐。
- 类型一致性：`search_multi` 签名在 T3 定义、T4 消费；`RetrievedChunk` 新字段在 T3 唯一构造点；`PgVectorStore` 方法签名与协议逐字一致（T1 定义 T2 实现）。
- Review Focus 五条均落测试（T3/T4/T6/T2）。
- 比例：计划 ≈ 设计文档长度，无实现体转写（PgVectorStore 仅签名+SQL 形状）。
