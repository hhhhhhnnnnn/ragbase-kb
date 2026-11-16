# ragbase M1（骨架 + 配置 + 数据库 + 知识库 CRUD）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 搭起 ragbase 项目骨架：FastAPI 应用 + 单文件 YAML 配置 + loguru 日志 + SQLAlchemy 2.0 六张表 + 知识库 CRUD 全链路（service → API），全部带测试并可真实启动。

**Architecture:** api/services/db/core 四层目录；`Settings`（pydantic-settings + config.yaml）是唯一切入点；`get_session` 是唯一 FastAPI 数据库依赖，测试用 dependency_overrides 换成 tmp sqlite。M1 不含任何模型/RAG/Agent/MCP 逻辑，只为后续里程碑立好地基和接口。

**Tech Stack:** Python ≥3.10,<3.13 / FastAPI + uvicorn / SQLAlchemy ≥2.0 / pydantic ≥2.7 + pydantic-settings / loguru / PyYAML / pytest + httpx

**Spec:** `docs/superpowers/specs/2026-11-12-rag-agent-mcp-base-design.md`（本计划实现其里程碑 1；开工时本计划与设计文档一并复制到 `D:\GithubDevelop\ragbase\docs\` 下随仓库走）

## Global Constraints

- 项目根：`D:\GithubDevelop\ragbase`（**在当前会话工作区之外**——执行本计划需要一个以该目录为工作区的新会话，或对每次跨目录写入逐一授权；推荐前者）
- Python `>=3.10,<3.13`；Windows 与 Linux 均须可运行（一律 pathlib，禁止硬编码 `/tmp`、禁止 `\\` 字面路径）
- 配置：pydantic-settings + 单文件 `config.yaml`；环境变量 `RAGBASE_ROOT` 覆盖数据根目录，默认为项目根
- 数据目录（Settings 加载时自动创建，mkdir parents）：`data/logs`、`data/uploads`、`data/vectorstores`
- 默认数据库 URI：`sqlite:///./data/ragbase.db`（相对 `root` 解析）
- ORM 一律 SQLAlchemy 2.0 风格：`DeclarativeBase` + `Mapped` + `mapped_column`；主键一律 `Integer` 自增；JSON 列用 `sqlalchemy.JSON`
- 六张表名与列名严格按设计文档 §6：`kb` / `kb_file` / `kb_chunk` / `conversation` / `message` / `mcp_connection`；时间字段一律 `*_time` 后缀（创建 `create_time`、更新 `update_time`），禁止 `_at`
- API 前缀 `/api/v1`；错误码：重名建库 → 409，不存在 → 404，非法参数 → 422（FastAPI 默认）；健康检查 `/health`
- kb 名称校验正则：`^[\w-]+$`（1-100 字符；`\w` unicode 语义，允许中文，拒绝空格与 `/`）
- `embed_model` 建库绑定：创建时必填，**不接受更新**（设计决策 §10-3）
- M1 依赖及版本下限：`fastapi>=0.110`、`uvicorn[standard]>=0.29`、`sqlalchemy>=2.0,<2.1`、`pydantic>=2.7,<3`、`pydantic-settings>=2.3,<3`、`loguru>=0.7`、`pyyaml>=6`、`sse-starlette>=2`；dev 组：`pytest>=8`、`httpx>=0.27`、`ruff>=0.4`

## Review Focus

1. **路径不安全的知识库名**（含 `/`、空格、`..`）：会被 422 拒绝，绝不能落盘（后续 M2 会按名建向量目录）。测试见 Task 3 Step 1 的 `test_create_kb_rejects_path_unsafe_name`。
2. **config.yaml 缺失或损坏**：应用必须以内置默认值启动并告警，不能崩溃。测试见 Task 1 Step 1 的 `test_settings_defaults_without_yaml`。
3. **在不同 cwd 下启动**：数据目录必须相对 `RAGBASE_ROOT`（默认锚定项目根 `Path(__file__)` 上溯），不能相对进程 cwd 落库。测试见 Task 1 Step 1 的 `test_root_anchors_to_package_not_cwd`。
4. **重复建库**：唯一约束必须以 409 友好返回，不能 500 裸异常。测试见 Task 4 Step 1 的 `test_create_duplicate_kb_returns_409`。
5. **试图更新 embed_model**：必须 422 显式拒绝（禁止直接换模型是设计决策）。测试见 Task 4 Step 1 的 `test_update_embed_model_rejected`。

---

### Task 1: 项目骨架 + 配置 + 日志

**Files:**
- Create: `pyproject.toml`、`.gitignore`、`config.yaml`、`app/__init__.py`、`app/core/__init__.py`、`app/core/config.py`、`app/core/logger.py`
- Test: `tests/test_config.py`、`tests/conftest.py`（conftest 的 `settings` fixture 在本任务一并建立，供后续任务复用）

**Interfaces:**
- Produces: `app.core.config.get_settings() -> Settings`（`lru_cache` 包装；`Settings` 字段：`root: Path`、`database_url: str = "sqlite:///./data/ragbase.db"`、`log_level: str = "INFO"`、`default_embed_model: str = "bge-large-zh-v1.5"`、`api_host: str = "127.0.0.1"`、`api_port: int = 8900`；属性 `data_dir`、`vectorstores_dir`、`logs_dir` 均 `root/data` 下派生）；`app.core.logger.get_logger(name: str) -> Logger`（loguru，控制台 + `logs_dir` 文件双 sink）
- `app/__init__.py` 含 `__version__ = "0.1.0"`

- [ ] **Step 1: Write the failing test**

`tests/test_config.py`：

```python
from pathlib import Path

from app.core.config import get_settings


def test_settings_defaults_without_yaml(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.database_url == "sqlite:///./data/ragbase.db"
    assert s.api_port == 8900
    assert s.default_embed_model == "bge-large-zh-v1.5"


def test_root_anchors_to_package_not_cwd(tmp_path, monkeypatch):
    monkeypatch.delenv("RAGBASE_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)          # 换 cwd 再取配置
    get_settings.cache_clear()
    s = get_settings()
    assert s.root.resolve() != tmp_path.resolve()  # root 锚定项目根，不随 cwd 漂移


def test_make_dirs_creates_data_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert (s.data_dir / "logs").is_dir()
    assert (s.data_dir / "uploads").is_dir()
    assert (s.data_dir / "vectorstores").is_dir()


def test_yaml_overrides_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    yaml_path = Path(__file__).resolve().parent.parent / "config.yaml"
    original = yaml_path.read_text(encoding="utf-8")
    yaml_path.write_text("api_port: 9001\n", encoding="utf-8")
    try:
        get_settings.cache_clear()
        assert get_settings().api_port == 9001
    finally:
        yaml_path.write_text(original, encoding="utf-8")  # 还原模板，避免污染仓库与其余用例
        get_settings.cache_clear()
```

`tests/conftest.py`：

```python
import pytest
from app.core.config import get_settings


@pytest.fixture()
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()
```

（`test_root_anchors_to_package_not_cwd` 只验证一件事：未设 `RAGBASE_ROOT` 时 root 默认 = `PROJECT_ROOT = Path(__file__).resolve().parents[2]`（即项目根），换 cwd 后不漂移。）

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_config.py -v`
Expected: FAIL（`ModuleNotFoundError: app.core.config`）

- [ ] **Step 3: Implement**

- `pyproject.toml`：`[project]` 表，`name = "ragbase"`、`requires-python = ">=3.10,<3.13"`、依赖按 Global Constraints 逐条列出；`[project.optional-dependencies] dev = ["pytest>=8", "httpx>=0.27", "ruff>=0.4"]`；`[build-system]` 用 `setuptools`；`[tool.pytest.ini_options] testpaths = ["tests"]`
- `app/core/config.py`：`Settings(BaseSettings)` 带 `model_config = SettingsConfigDict(yaml_file=PROJECT_ROOT / "config.yaml", yaml_file_encoding="utf-8")`；`root` 默认 `PROJECT_ROOT`，`yaml` 加载失败（文件缺失/损坏）时吞掉异常、取全默认值并 `logger.warning`；`get_settings` 为 `@lru_cache` 的工厂；`PROJECT_ROOT = Path(__file__).resolve().parents[2]`；`Settings` 构造（含校验与目录创建）集中在 `get_settings` 内：先建目录再返回
- `app/core/logger.py`：`get_logger(name)` 用 loguru `logger.remove()` 后加 console sink（level 取 `get_settings().log_level`）与 `logs_dir / f"{name}.log"` 文件 sink（rotation="10 MB", retention=5, enqueue=True）
- `config.yaml` 模板：六个字段全量注释示例（值与默认一致）
- `.gitignore`：`data/`、`__pycache__/`、`.venv/`、`*.egg-info/`
- `git init`（若尚未初始化）

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_config.py -v`
Expected: PASS（4 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml .gitignore config.yaml app/ tests/
git commit -m "feat(core): project skeleton, yaml settings and loguru logger"
```

---

### Task 2: 数据库层（engine + 六张表）

**Files:**
- Create: `app/db/__init__.py`、`app/db/base.py`、`app/db/models.py`
- Modify: `tests/conftest.py`（追加 `session` fixture）
- Test: `tests/test_db_models.py`

**Interfaces:**
- Consumes: Task 1 的 `get_settings()`
- Produces: `app.db.base.Base`（`DeclarativeBase`）、`get_engine() -> Engine`（惰性单例，按 `get_settings().database_url` 建引擎，sqlite 时 `connect_args={"check_same_thread": False}`）、`init_db() -> None`（`Base.metadata.create_all(get_engine())`）、`get_session() -> Iterator[Session]`（FastAPI 依赖，yield 事务型 Session）；`app.db.models` 六个模型类：`KB`、`KBFile`、`KBChunk`、`Conversation`、`Message`、`MCPConnection`（表名/列名按设计文档 §6；`kb.name` 与 `mcp_connection.server_name` 均有 `unique=True`）

- [ ] **Step 1: Write the failing test**

`tests/test_db_models.py`：

```python
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import KB, MCPConnection


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/t.db")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_create_all_six_tables(session):
    names = set()
    with session.bind.connect() as c:
        names = {r[0] for r in c.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"kb", "kb_file", "kb_chunk", "conversation", "message",
            "mcp_connection"} <= names


def test_kb_name_unique(session):
    session.add(KB(name="samples", description="", embed_model="bge-large-zh-v1.5"))
    session.commit()
    session.add(KB(name="samples", description="", embed_model="bge-large-zh-v1.5"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_kb_columns_roundtrip(session):
    session.add(KB(name="中文库", description="d", embed_model="bge"))
    session.commit()
    kb = session.execute(select(KB)).scalar_one()
    assert kb.name == "中文库" and kb.id == 1 and kb.create_time is not None


def test_mcp_connection_server_name_unique(session):
    session.add(MCPConnection(server_name="github", transport="stdio", enabled=True))
    session.commit()
    session.add(MCPConnection(server_name="github", transport="sse", enabled=True))
    with pytest.raises(IntegrityError):
        session.commit()
```

`tests/conftest.py` 追加（供 Task 3/4 用）：

```python
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base


@pytest.fixture()
def session(settings):
    engine = create_engine(f"sqlite:///{settings.root}/test.db")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_db_models.py -v`
Expected: FAIL（`ModuleNotFoundError: app.db.models`）

- [ ] **Step 3: Implement**

- `app/db/models.py`：六个类，字段按设计文档 §6 逐列落名：`kb(id, name unique, description, embed_model, create_time)`；`kb_file(id, kb_id FK, filename, path, status, chunk_count, create_time)`；`kb_chunk(id, file_id FK, kb_id FK, chunk_index, content, meta_json JSON)`；`conversation(id, title, kb_id FK 可空, create_time)`；`message(id, conversation_id FK, role, content, tool_calls_json JSON, refs_json JSON, create_time)`；`mcp_connection(id, server_name unique, transport, command 可空, args_json JSON, url 可空, headers_json JSON, env_json JSON, cwd 可空, timeout, enabled, description 可空)`；`create_time` 用 `mapped_column(DateTime, default=func.now())`
- `app/db/base.py`：模块级 `_engine: Engine | None`；`get_engine()` 惰性初始化；`init_db()`、`get_session()`（`with Session(get_engine()) as s: yield s`）

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_db_models.py tests/test_config.py -v`
Expected: PASS（新旧用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/db/ tests/
git commit -m "feat(db): sqlalchemy 2.0 engine and six domain tables"
```

---

### Task 3: 知识库 service 层

**Files:**
- Create: `app/services/__init__.py`、`app/services/errors.py`、`app/services/kb_service.py`
- Test: `tests/test_kb_service.py`

**Interfaces:**
- Consumes: Task 2 的 `KB` 模型与 Session 用法；Task 1 的 `get_settings().vectorstores_dir`
- Produces（后续 API 层依赖的精确签名）:
  - `class KbExistsError(Exception)`、`class KbNotFoundError(Exception)`（`app/services/errors.py`）
  - `create_kb(session: Session, *, name: str, description: str, embed_model: str) -> KB`（重名抛 `KbExistsError`）
  - `get_kb(session: Session, name: str) -> KB | None`
  - `list_kbs(session: Session) -> list[KB]`
  - `update_kb(session: Session, name: str, *, description: str) -> KB | None`（不存在返回 None）
  - `delete_kb(session: Session, name: str) -> bool`（不存在 False；存在则删行并 `rmtree` `vectorstores_dir/<name>`（存在才删），返回 True）

- [ ] **Step 1: Write the failing test**

`tests/test_kb_service.py`：

```python
import pytest

from app.services import kb_service as kbs
from app.services.errors import KbExistsError


def _mk(session, name="samples"):
    return kbs.create_kb(session, name=name, description="d",
                         embed_model="bge-large-zh-v1.5")


def test_create_and_get_roundtrip(session):
    kb = _mk(session)
    assert kb.id is not None
    assert kbs.get_kb(session, "samples") is kb
    assert kbs.get_kb(session, "nope") is None


def test_create_duplicate_raises(session):
    _mk(session)
    with pytest.raises(KbExistsError):
        _mk(session)


def test_create_kb_rejects_path_unsafe_name(session):
    # Review Focus #1：路径不安全名必须在 pydantic 层被拦（API 层 422），
    # service 层对 `/`、`..` 仍做二次防御并抛 ValueError
    for bad in ("a/b", "..", "a b"):
        with pytest.raises(ValueError):
            kbs.create_kb(session, name=bad, description="", embed_model="e")


def test_list_and_update(session):
    _mk(session); _mk(session, "kb2")
    assert {k.name for k in kbs.list_kbs(session)} == {"samples", "kb2"}
    updated = kbs.update_kb(session, "samples", description="new")
    assert updated.description == "new"
    assert kbs.update_kb(session, "ghost", description="x") is None


def test_delete_removes_row_and_vector_dir(session, settings):
    kb = _mk(session)
    vdir = settings.vectorstores_dir / kb.name
    vdir.mkdir(parents=True)
    (vdir / "idx.faiss").write_text("x", encoding="utf-8")
    assert kbs.delete_kb(session, kb.name) is True
    assert kbs.get_kb(session, kb.name) is None
    assert not vdir.exists()
    assert kbs.delete_kb(session, kb.name) is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_kb_service.py -v`
Expected: FAIL（`ModuleNotFoundError: app.services.kb_service`）

- [ ] **Step 3: Implement**

- `errors.py`：两个异常类，空实现即可
- `kb_service.py`：五个函数按 Interfaces 签名实现；`create_kb` 先 `get_kb` 判重（唯一约束兜底），服务层二次名校验复用 `NAME_RE = re.compile(r"^[\w-]+$")`，不匹配抛 `ValueError`；`delete_kb` 用 `shutil.rmtree(..., ignore_errors=True)`，目录来自 `get_settings().vectorstores_dir`

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_kb_service.py -v`
Expected: PASS（5 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/services/ tests/test_kb_service.py
git commit -m "feat(services): kb CRUD service with duplicate and path-safety guards"
```

---

### Task 4: KB API 路由 + FastAPI 应用装配

**Files:**
- Create: `app/api/__init__.py`、`app/api/schemas.py`、`app/api/kb.py`、`app/main.py`
- Modify: `tests/conftest.py`（追加 `client` fixture）
- Test: `tests/test_kb_api.py`

**Interfaces:**
- Consumes: Task 3 的 `kb_service` 五函数与两个异常；Task 2 的 `get_session` 依赖、`init_db`
- Produces: `app.api.kb.kb_router`（`APIRouter(prefix="/api/v1/kb", tags=["kb"])`）；`app.main.create_app() -> FastAPI`（含 `/health` 返回 `{"status": "ok", "version": __version__}`；启动时 `init_db()`；鉴权中间件仅留注释占位）；schemas：`KbCreate(name: str = Field(pattern=r"^[\w-]+$", min_length=1, max_length=100), description: str = "", embed_model: str = Field(min_length=1))`、`KbUpdate(description: str)`、`KbOut(id, name, description, embed_model, create_time)`（`from_attributes=True`）
- 路由契约（精确状态码）：`POST /api/v1/kb` → 200 + `KbOut`；重名 → 409；`GET /api/v1/kb` → 200 + `list[KbOut]`；`GET /api/v1/kb/{name}` → 200 / 404；`PUT /api/v1/kb/{name}` → 200 / 404；**schema 只收 `description`，请求体出现 `embed_model` 即 422**（extra="forbid"）；`DELETE /api/v1/kb/{name}` → 200 `{"ok": true}` / 404

- [ ] **Step 1: Write the failing test**

`tests/test_kb_api.py`：

```python
CREATE_BODY = {"name": "samples", "description": "d",
               "embed_model": "bge-large-zh-v1.5"}


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_kb_crud_flow(client):
    assert client.post("/api/v1/kb", json=CREATE_BODY).status_code == 200
    r = client.get("/api/v1/kb/samples")
    assert r.status_code == 200 and r.json()["embed_model"] == "bge-large-zh-v1.5"
    assert client.get("/api/v1/kb").json()[0]["name"] == "samples"
    assert client.put("/api/v1/kb/samples",
                      json={"description": "n"}).json()["description"] == "n"
    assert client.delete("/api/v1/kb/samples").json() == {"ok": True}
    assert client.get("/api/v1/kb/samples").status_code == 404


def test_create_duplicate_kb_returns_409(client):
    client.post("/api/v1/kb", json=CREATE_BODY)
    assert client.post("/api/v1/kb", json=CREATE_BODY).status_code == 409


def test_create_kb_path_unsafe_name_422(client):
    assert client.post(
        "/api/v1/kb", json={**CREATE_BODY, "name": "a/b"}).status_code == 422


def test_get_missing_kb_returns_404(client):
    assert client.get("/api/v1/kb/ghost").status_code == 404


def test_update_embed_model_rejected(client):
    client.post("/api/v1/kb", json=CREATE_BODY)
    r = client.put("/api/v1/kb/samples",
                   json={"description": "x", "embed_model": "other"})
    assert r.status_code == 422
```

`tests/conftest.py` 追加：

```python
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base, get_session
from app.main import create_app


@pytest.fixture()
def client(settings):
    engine = create_engine(
        f"sqlite:///{settings.root}/api.db",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    def _override():
        with Session(engine) as s:
            yield s

    app = create_app()
    app.dependency_overrides[get_session] = _override
    with TestClient(app) as c:
        yield c
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_kb_api.py -v`
Expected: FAIL（`ModuleNotFoundError: app.main`）

- [ ] **Step 3: Implement**

- `app/api/kb.py`：五个路由函数按契约实现；service 异常映射：`KbExistsError` → `HTTPException(409, detail=f"知识库已存在: {name}")`、service 返回 None 的 get/put/delete → `HTTPException(404, detail=f"知识库不存在: {name}")`；统一 `session: Session = Depends(get_session)`
- `app/main.py`：`create_app()` 内 `FastAPI(title="ragbase", version=__version__)`、lifespan 里 `init_db()`、注册 `kb_router`、`GET /health`；鉴权中间件留一行注释占位（设计非目标）
- 注意：`create_app` 内不要在导入期调用 `get_settings()`（保证测试 override 生效），`init_db` 放 lifespan

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_kb_api.py -v`
Expected: PASS（6 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/api/ app/main.py tests/
git commit -m "feat(api): kb CRUD routes and FastAPI app assembly"
```

---

### Task 5: 真实启动冒烟 + README

**Files:**
- Modify: `README.md`（新建）
- Test: 复用 `tests/test_kb_api.py`（全量回归）

**Interfaces:**
- Consumes: Task 4 的 `create_app()`；Task 1 的 `api_host/api_port`
- Produces: 可执行启动命令 `python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8900`；README 快速开始（安装、配置、建库 curl 示例、启动）

- [ ] **Step 1: 全量回归**

Run: `python -m pytest -v`
Expected: PASS（Task 1-4 全部用例绿）

- [ ] **Step 2: 真实 uvicorn 冒烟**

```bash
python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8900
# 另开终端：
curl http://127.0.0.1:8900/health
```

Expected: `{"status":"ok","version":"0.1.0"}`；且项目根出现 `data/ragbase.db` 与 `data/logs/`（Review Focus #3 的真实环境验证：在任意其他 cwd 下重复本步，数据仍落在项目根）
完成后 Ctrl+C 停掉服务。

- [ ] **Step 3: 写 README.md**

内容四节：项目简介（一句话 + 设计文档链接）、安装（`python -m venv .venv` + `pip install -e ".[dev]"`）、配置（config.yaml 六字段表 + `RAGBASE_ROOT` 说明）、快速开始（建库 curl 示例 + 启动命令 + /health）。

- [ ] **Step 4: Commit**

```bash
git add README.md
git commit -m "docs: quickstart readme and boot verification"
```
