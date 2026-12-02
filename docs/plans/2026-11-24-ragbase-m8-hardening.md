# M8 硬化 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 陌生人可安全配置（模板化密钥）、升级不删库（alembic 自动迁移）、一键全量门禁；顺手清 M7 两个 deferred minor。

**Architecture:** config.yaml 移出版本控制（模板 example 入库）；alembic 以"代码锚定项目根 + 运行时同源 URL"接入，init_db 三态化（全新=create_all+stamp / 存量无版本=stamp / 有版本=upgrade head），降级回退裸 create_all；check.ps1 串行三套件。

**Tech Stack:** alembic≥1.13,<2（程序化 API：`alembic.command.stamp/upgrade`）；pydantic-settings 既有 env 优先链；PowerShell 门禁脚本。

**Spec:** docs/specs/2026-11-24-m8-hardening-design.md

## Global Constraints

- 禁止代理 git add/commit/rm --cached：config.yaml 出 index 由用户提交时自行执行（README/最终报告写明命令）。
- alembic.ini / migrations/ 锚 `PROJECT_ROOT`，不随 `RAGBASE_ROOT`（数据目录）漂移；DB URL 必须经 `_resolve_database_url()` 与运行时同源。
- `init_db()` 永不抛：alembic 缺失/迁移目录缺失 → warning + 裸 create_all 兜底。
- 文档中文；沿用项目测试风格（tmp_path + monkeypatch + cache_clear）。

## Review Focus

1. example 模板与 Settings 字段漂移（加字段忘更新模板）→ Task 1 同步回归测试。
2. 全新库 / 存量无版本库 / 有版本库三态在真实 alembic 下的行为 → Task 3 三态测试。
3. baseline 与 create_all 的 schema 漂移 → Task 3 一致性测试。
4. alembic 缺失或目录缺失时应用仍可启动（降级路径）→ Task 3 降级测试（monkeypatch 掉迁移目录）。
5. check.ps1 任一套件失败必须非零退出 → Task 4 实跑验收（含故意注入失败的验证）。

---

### Task 1: C 密钥治理——模板入库 + 实文件出库 + 同步测试

**Files:**
- Create: `config.example.yaml`
- Modify: `.gitignore`（追加 `config.yaml`）
- Modify: `tests/test_config.py`（+2 用例）
- Modify: `README.md`（快速开始段）

**Interfaces:**
- Produces: `PROJECT_ROOT/config.example.yaml`（Task 1 测试消费）。

- [ ] **Step 1: RED**——test_config.py 追加：

```python
def test_config_example_in_sync_with_settings(tmp_path, monkeypatch):
    # M8 密钥治理：模板必须与 Settings 字段同步（加字段忘更新模板 → 这里红）
    from pathlib import Path
    example = Path(__file__).resolve().parent.parent / "config.example.yaml"
    assert example.is_file(), "config.example.yaml 不存在"
    text = example.read_text(encoding="utf-8")
    keys = {line.split(":")[0].strip() for line in text.splitlines()
            if line and not line.strip().startswith("#") and ":" in line}
    unknown = keys - set(Settings.model_fields)
    assert not unknown, f"example 里有 Settings 不认识的字段: {unknown}"


def test_config_example_parses_with_empty_secrets(tmp_path, monkeypatch):
    from pathlib import Path
    example = Path(__file__).resolve().parent.parent / "config.example.yaml"
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    monkeypatch.setitem(Settings.model_config, "yaml_file", example)
    get_settings.cache_clear()
    s = get_settings()
    assert s.llm_api_key == "" and s.embedding_api_key == "" and s.search_api_key == "" and s.api_token == ""
```

跑：`pytest tests/test_config.py -q` → 2 failed（文件不存在）。
- [ ] **Step 2: GREEN**——写 `config.example.yaml`（对照 config.yaml 全字段+注释，密钥值留空字符串、api_token 留空、文件头注明"复制为 config.yaml 使用"）；`.gitignore` 追加 `config.yaml`（独立一行，注释注明含真实密钥）；README 快速开始补模板复制说明。
- [ ] **Step 3:** `pytest tests/test_config.py -q` 绿。

### Task 2: B1 骨架——alembic 安装 + ini/env.py 接线

**Files:**
- Modify: `pyproject.toml`（dependencies 加 `alembic>=1.13,<2`）
- Create: `alembic.ini`、`migrations/env.py`、`migrations/script.py.mako`（`alembic init migrations` 生成后改 env.py）

**Interfaces:**
- Produces: 可被 `alembic.command` 程序化调用的配置（Task 3 消费）；env.py 的 `run_migrations_online` 用 `_resolve_database_url()`。

- [ ] **Step 1:** `pip install alembic`（.venv）+ pyproject 依赖声明。
- [ ] **Step 2:** `alembic init migrations`；改 `env.py`：删 offline 分支保留可跑、`target_metadata` 导入 Base+models、online URL 用 `from app.db.base import _resolve_database_url`（settings 读取延迟到运行时，尊重 RAGBASE_ROOT）；alembic.ini 只留必要的（sqlalchemy.url 留空注释——运行时注入）。
- [ ] **Step 3: 验证**：`$env:RAGBASE_ROOT='D:\tmp\alembic-smoke'` 下 `alembic upgrade head`（尚无迁移应报"无 revision"或空跑成功）+ `alembic current`。此时无 baseline，能连通即可。

### Task 3: B1 核心——baseline 迁移 + init_db 三态

**Files:**
- Create: `migrations/versions/*_baseline.py`（autogenerate 产物微调）
- Modify: `app/db/base.py`（init_db 三态 + 降级）
- Test: `tests/test_migrations.py`（新）

**Interfaces:**
- Consumes: Task 2 的 alembic 骨架。
- Produces: `init_db()` 新行为；`PROJECT_ROOT/migrations/`。

- [ ] **Step 1: RED**——tests/test_migrations.py：

```python
"""M8 alembic 三态启动 + baseline 一致性。alembic.ini/migrations 锚项目根，DB 指向 tmp。"""
import sqlite3
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.db.base import init_db

TABLES = {"kb", "kb_file", "kb_chunk", "conversation", "message", "mcp_connection"}


def _db_path():
    url = get_settings().database_url  # 已按 root 解析为绝对 sqlite 路径
    return Path(url.removeprefix("sqlite:///"))


def _table_names(db: Path) -> set[str]:
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r[0] for r in rows}


def test_fresh_db_creates_and_stamps_head(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    init_db()
    names = _table_names(_db_path())
    assert TABLES <= names
    assert "alembic_version" in names  # 已 stamp


def test_baseline_matches_create_all(tmp_path, monkeypatch):
    # 一致性：alembic upgrade 建出的表集合 == create_all 的表集合（防漂移）
    ...
    # 实现：先 init_db() 出 create_all 版库 A（tmp/a），另建空库 B（tmp/b）跑程序化 upgrade head，比表集合


def test_legacy_db_gets_stamped(tmp_path, monkeypatch):
    # 存量库（有业务表、无 alembic_version）→ stamp，不炸、数据不动
    ...


def test_degrades_without_migrations_dir(tmp_path, monkeypatch):
    # 降级：migrations/ 缺失 → warning + 裸 create_all，仍建出 6 表
    ...
```

（四个用例的详细断言在实现时按上述语义写全；跑 → RED：init_db 尚不 stamp/不 upgrade。）
- [ ] **Step 2: baseline**——`RAGBASE_ROOT` 指向空目录跑 `alembic revision --autogenerate -m baseline`，检查产物含 6 表 create_table，手工核对无多余对象。
- [ ] **Step 3: GREEN**——init_db 三态实现（判定：库文件不存在 / `alembic_version` 表缺失 / 存在；程序化 `alembic.command.Config(PROJECT_ROOT/"alembic.ini")` + `stamp/upgrade`；try/except 兜底回退 create_all + logger.warning）。
- [ ] **Step 4:** `pytest tests/test_migrations.py -q` 绿 → 全量 `pytest -q` 绿（所有 TestClient 测试经新 init_db 路径）。

### Task 4: D 门禁 + F 小项清账

**Files:**
- Create: `scripts/check.ps1`
- Modify: `README.md`（门禁段 + curl 带令牌示例行）
- Modify: `web/src/components/AuthGate.tsx`（open 时 focus+select）
- Modify: `app/main.py`（`__main__` 读 settings）

- [ ] **Step 1:** check.ps1：`pytest -q` → `web: npx vitest run` → `web: npm run build`，`$LASTEXITCODE` 任一非零即 exit 1，结尾打印 PASS。
- [ ] **Step 2:** README：质量门禁段；部署 blockquote 加 `curl -H "Authorization: Bearer <token>"` 示例行。
- [ ] **Step 3:** AuthGate：Modal open 后（useEffect on open）`inputRef.current?.focus(); inputRef.current?.select()`（Input.Password ref 经 `iconRender`? 用原生 querySelector 兜底）——保持构建绿。
- [ ] **Step 4:** `main.py.__main__`：`uvicorn.run("app.main:create_app", host=get_settings().api_host, port=get_settings().api_port)`。
- [ ] **Step 5: 验收**：实跑 `powershell -File scripts/check.ps1` 全绿；故意注入一次失败验证非零退出后还原。

### 交付

最终报告 + `git rm --cached config.yaml` 提交指引；提交由用户执行。
