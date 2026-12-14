# PostgreSQL 切换（产品级数据层）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ragbase 数据层从 SQLite 切换到 PostgreSQL（本机 127.0.0.1:5432，账号 admin/admin），主库 + LangGraph 检查点双落 PG；SQLite 路径保留为测试回退，不做历史数据迁移（全新开始 + 种子 admin）。

**Architecture:** 纯增量延续。①`app/db/base.py` 增 PG 引擎分支（`pool_pre_ping`，保留 sqlite 分支供测试）；②lifespan 检查点装配双路径——PG 时用官方 `AsyncPostgresSaver`（`setup()` 幂等建检查点表），sqlite 时维持 `AsyncSqliteSaver`；`init_checkpointer` 泛化为注册异步关闭回调；③config.yaml 的 `database_url` 切 `postgresql+psycopg://`（代码默认值保持 sqlite，测试不依赖 PG）；④全新 PG 库走既有 `init_db` 三态逻辑（create_all + stamp head，模型类型均方言中立）；⑤`scripts/seed_admin.py` 幂等种子 admin。

**Tech Stack:** psycopg[binary]（SQLAlchemy 驱动）、langgraph-checkpoint-postgres（AsyncPostgresSaver）、alembic（既有，仅 stamp）、pytest（既有 sqlite 套件不动）。

**Spec:**
- PG 实例：127.0.0.1:5432，用户/密码 admin/admin（Task 0 验证建库权限；库名 `ragbase`）
- 数据策略：**全新开始**（用户已确认方向）；旧 `data/ragbase.db`、`data/checkpoints.db` 文件保留不删（回滚通道），PG 库只种 admin
- 测试策略：全量 sqlite 套件必须保持绿（conftest 不动）；PG 侧以真实服务验收（登录/建会话/消息落库/检查点表存在）
- 回滚：config.yaml 恢复 sqlite URL + 重启即回（代码双路径并存，无单向门）

## Global Constraints

- **不改** `app/api/chat.py` / `app/api/conversations.py` / `app/api/auth.py` / `app/security.py` / `app/aiui/*`；触碰面限 `app/db/base.py`、`app/agent/graph.py`、`app/main.py`（lifespan）、`app/core/config.py`（默认值不动，仅必要时注释）、`config.yaml`、`scripts/`、`pyproject.toml`。
- **测试套件不依赖 PG**：conftest 的 sqlite 引擎路径不变；PG 只在真实服务验收与后续产品环境出现。
- **迁移纪律**：全新 PG 库走 `create_all + stamp head`（现有迁移链不执行——链内有 SQLite 时代写法，重建基线的需求延后到首次需要增量迁移时）；此后新增迁移必须方言中立（写进约束）。
- **弱密码提示**：admin/admin 在 PG 侧同样成立（本地库），交付说明里保留提醒。

## Review Focus

1. **双路径不串扰**：sqlite URL 时行为与现状逐字节一致（tests 全绿即证）；postgresql URL 时 engine 无 sqlite 专属 connect_args。
2. **检查点生命周期**：PG 时 `setup()` 只建表不破坏数据（幂等）；关闭时 ctx/pool 正确释放（lifespan finally）；`adelete_thread`（删会话清检查点）在 AsyncPostgresSaver 上可用。
3. **create_all 的 PG 兼容**：models 全部类型方言中立（String/Text/DateTime/SmallInteger/Boolean/JSON/server_default=text('0')）；`func.now()` 默认值在 PG 可用。
4. **conninfo 派生**：`postgresql+psycopg://` → `postgresql://`（psycopg 直连 DSN），不误伤含特殊字符的密码（admin 无特殊字符，仍按 URL 编码规则处理）。
5. **种子幂等**：users 表空才插入 admin；重复执行不报错不重复。

---

### Task 0: 依赖与 PG 建库（探察 + 环境）

**Files:**
- Modify: `pyproject.toml`（dependencies 增 `psycopg[binary]`、`langgraph-checkpoint-postgres`）
- 无代码改动

- [ ] venv 安装两依赖；`pyproject.toml` 登记版本
- [ ] psycopg 连 `postgresql://admin:admin@127.0.0.1:5432/postgres` → 验证权限；autocommit `CREATE DATABASE ragbase`（已存在则容忍 42P04 duplicate_database）
- [ ] 记录 PG 版本到账本（SELECT version()）

### Task 1: db/base.py PG 引擎支持（TDD）

**Files:**
- Modify: `app/db/base.py`（`database_conninfo()` 派生函数 + get_engine PG 分支 `pool_pre_ping=True`）
- Test: `tests/test_db_base.py`（纯函数单测：sqlite URL 原样、`postgresql+psycopg://` → `postgresql://`、含特殊字符密码的 URL 编码派生）

- [ ] Step 1 写失败测试（database_conninfo 三例 + get_engine 对 pg URL 不带 sqlite connect_args 可以用引擎属性断言）
- [ ] Step 2 跑 FAIL → Step 3 实现 → Step 4 PASS

### Task 2: 检查点双路径（lifespan + graph closer 泛化）

**Files:**
- Modify: `app/main.py`（lifespan：按 URL 分支 PG=AsyncPostgresSaver(ctx + setup()) / sqlite=现状；finally 关闭）
- Modify: `app/agent/graph.py`（`init_checkpointer(saver, closer=None)` 泛化 + `close_checkpointer` 优先调用 closer；docstring 更新）
- Test: 既有套件回归（MemorySaver 回落路径不变）；PG 路径真实服务验收（Task 3）

- [ ] Step 1 全量 sqlite 套件先跑一遍留基线（237 passed）
- [ ] Step 2 实现（graph.py closer 泛化先行，单跑既有 test_checkpoint_persistence 等 checkpoint 相关测试确认不破）
- [ ] Step 3 main.py lifespan 双路径（PG 分支失败要 fail-fast 且日志可辨）
- [ ] Step 4 全量回归 PASS

### Task 3: config 切换 + 种子 + 真实服务验收

**Files:**
- Modify: `config.yaml`（`database_url: postgresql+psycopg://admin:admin@127.0.0.1:5432/ragbase`；原 sqlite 行留注释）
- Create: `scripts/seed_admin.py`（幂等：users 空时插 admin/admin；venv python 运行）

- [ ] config 切换 → 重启 8900 → 依序验收：①启动日志显示 PG create_all+stamp ②`login admin/admin` 200 ③真实对话一轮 → PG 库 `message` 表有行、`conversation` 归属正确 ④langgraph 检查点表存在（`checkpoints`/`checkpoint_blobs` 等）⑤WS 审批流抽一次（interrupt 落 PG）
- [ ] seed_admin 幂等复跑验证（不重复不报错）

### Task 4: 门禁收口

- [ ] 全量 sqlite 套件 PASS（预期 237）
- [ ] `e2e_login_check.py` 复跑 21/21（此时后端=PG；其 scenario C 临时实例仍 sqlite——顺带验证 sqlite 分支共存）
- [ ] 账本检查点（PG 版本、遗留清单：alembic pg 基线重建延后、admin/admin 弱密码提醒）

## 风险与对策

| 风险 | 对策 |
|---|---|
| 现有迁移链在 PG 上不可执行 | 全新库走 create_all+stamp，不跑旧链；后续增量迁移要求方言中立（约束已写） |
| AsyncPostgresSaver 生命周期（ctx 未退出泄漏连接池） | lifespan finally 里 `__aexit__`；closer 泛化统一关闭路径 |
| psycopg 二进制轮 Windows 兼容 | Task 0 先装先连，失败即停（换 psycopyg3 兜底方案再议） |
| admin 账号缺 CREATE DATABASE 权限 | Task 0 验证；不足则请用户用超级用户建库或授权（阻塞项上报） |
| models 存在 SQLite 专属列类型 | Task 3 验收时 create_all 直接暴露；届时按报错逐列替换方言中立类型（纯增量） |

## 时间线

D1：Task 0-2（依赖/引擎/检查点）；D2：Task 3-4（切换/种子/验收/门禁）。约 1~1.5 个工作日。管理 blocks 页计划在此之上另出（其验收直接跑在 PG 上）。
