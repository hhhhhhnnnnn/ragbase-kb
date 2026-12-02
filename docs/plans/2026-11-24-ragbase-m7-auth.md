# M7 极简鉴权 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `api_token` 非空时 `/api/*` 默认拒绝、仅 Bearer token 放行；为空时行为与现状完全一致。

**Architecture:** FastAPI 全局依赖 `verify_api_token`（deps.py，只拦 `/api/*`），conftest 用 `dependency_overrides` 一行关掉（旧测试零改动）；前端 apiFetch/postSSE 统一带 `localStorage` 令牌头，401 广播事件由 AuthGate 弹窗录入。

**Tech Stack:** FastAPI Depends + secrets.compare_digest；React + TanStack Query + vitest(node env)。

**Spec:** docs/specs/2026-11-24-m7-auth-design.md

## Global Constraints

- **禁止代理提交**：本计划无 commit 步骤，全部提交由用户完成（用户长期规则）。
- 鉴权范围：仅 `request.url.path.startswith("/api/")`；`/health`、静态 SPA、`/docs` 永不拦。
- `api_token` 为空 = 鉴权关闭；环境变量 `RAGBASE_API_TOKEN` 优先于 config.yaml。
- 比较必须 `secrets.compare_digest`；失败响应 401 + `WWW-Authenticate: Bearer`。
- 前端 vitest 跑在 node 环境：localStorage/window 一律经 `globalThis` 访问（测试 stub）。
- 文档与代码注释中文；错误文案风格与现有 API 一致（中文短句）。

## Review Focus

1. SSE 端点（POST /api/v1/chat）带 token 必须放行、无 token 必须 401 → Task 4 live curl 矩阵钉死。
2. token 为空时的旧行为回归（旧客户端零打扰）→ Task 2 `test_api_disabled_by_default`。
3. 静态页与 /health 不误伤 → Task 2 `test_health_and_static_stay_open`。
4. 时序侧信道 → `secrets.compare_digest`（Task 2 实现步骤约束）。
5. 令牌轮换需重启（settings lru_cache）→ README 注明预期行为，不做热加载。

---

### Task 1: `Settings.api_token` 配置项

**Files:**
- Modify: `app/core/config.py`（`api_port` 之后加字段）
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `Settings.api_token: str = ""`；env 名 `RAGBASE_API_TOKEN`（Task 2 依赖）。

- [ ] **Step 1: 写失败测试**（追加到 test_config.py，沿用现有风格）

```python
def test_m7_config_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.api_token == ""


def test_api_token_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    monkeypatch.setenv("RAGBASE_API_TOKEN", "tk-env")
    get_settings.cache_clear()
    assert get_settings().api_token == "tk-env"
```

- [ ] **Step 2: 跑失败**：`python -m pytest tests/test_config.py -q` → 2 failed（属性不存在）
- [ ] **Step 3: 实现**：`config.py` api_port 后加 `api_token: str = ""` + 中文 docstring（空=关闭，生产必设，env 优先）
- [ ] **Step 4: 跑绿**：`python -m pytest tests/test_config.py -q` → 全绿

### Task 2: `verify_api_token` 依赖 + create_app 接线

**Files:**
- Modify: `app/api/deps.py`（新增依赖函数）
- Modify: `app/main.py`（create_app 挂全局依赖；**顺带更新第 1 行过时 docstring**——原写"鉴权为设计非目标"）
- Modify: `tests/conftest.py`（client fixture 一行 override）
- Create: `tests/test_auth_api.py`

**Interfaces:**
- Consumes: Task 1 的 `Settings.api_token`、现有 `get_settings()`。
- Produces: `verify_api_token(request: Request) -> None`（FastAPI 依赖，可被 dependency_overrides 覆盖）。

- [ ] **Step 1: 写失败测试**（新建 tests/test_auth_api.py）

```python
"""M7 极简鉴权：/api/* 默认拒绝；空 token=关闭；/health 与静态页永不拦。"""
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_embedder, get_llm, verify_api_token
from app.core.config import get_settings
from app.main import create_app
from tests.fakes import FakeChat, FakeEmbedder


@pytest.fixture()
def auth_client(session):
    """与 conftest.client 相同，但**不** override 鉴权依赖——专测鉴权本身。"""
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session  # type: ignore[name-defined]
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    app.dependency_overrides[get_llm] = lambda: FakeChat()
    with TestClient(app) as c:
        yield c


def _enable_token(monkeypatch):
    monkeypatch.setenv("RAGBASE_API_TOKEN", "tk-abc")
    get_settings.cache_clear()


def test_api_disabled_by_default(auth_client):
    # api_token 默认空 → 鉴权关闭，旧客户端零打扰
    assert auth_client.get("/api/v1/kb").status_code == 200


def test_health_and_static_stay_open(auth_client, monkeypatch):
    _enable_token(monkeypatch)
    assert auth_client.get("/health").status_code == 200
    assert auth_client.get("/").status_code != 401  # dist 缺失时 404，但绝不 401


def test_missing_token_rejected(auth_client, monkeypatch):
    _enable_token(monkeypatch)
    r = auth_client.get("/api/v1/kb")
    assert r.status_code == 401
    assert r.headers["WWW-Authenticate"] == "Bearer"


def test_wrong_scheme_rejected(auth_client, monkeypatch):
    _enable_token(monkeypatch)
    r = auth_client.get("/api/v1/kb", headers={"Authorization": "Basic abc"})
    assert r.status_code == 401


def test_wrong_token_rejected(auth_client, monkeypatch):
    _enable_token(monkeypatch)
    assert auth_client.get("/api/v1/kb", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_correct_token_passes(auth_client, monkeypatch):
    _enable_token(monkeypatch)
    r = auth_client.get("/api/v1/kb", headers={"Authorization": "Bearer tk-abc"})
    assert r.status_code == 200
```

（注：`session` 依赖与 override 写法从 conftest.client 抄，`get_session` 从 `app.db.base` 导入。）

- [ ] **Step 2: 跑失败**：`pytest tests/test_auth_api.py -q` → 前 3 个 fail（无鉴权，200/404 ≠ 401）
- [ ] **Step 3: 实现**：deps.py 加 `verify_api_token`（签名见 Interfaces；实现要点：空 token 或非 /api/ 路径直接 return；`Bearer ` 前缀校验；`secrets.compare_digest` 比较）；main.py `FastAPI(..., dependencies=[Depends(verify_api_token)])`；conftest.client 加 `app.dependency_overrides[verify_api_token] = lambda: None`
- [ ] **Step 4: 跑绿 + 全量回归**：`pytest tests/test_auth_api.py -q` 绿；`pytest -q` 全绿（152+6，证明 override 对旧测试零影响）

### Task 3: 前端令牌附带 + 401 事件

**Files:**
- Modify: `web/src/api/client.ts`
- Modify: `web/src/sse.ts`
- Test: `web/src/api/client.test.ts`、`web/src/sse.test.ts`（各追加）

**Interfaces:**
- Produces: `getStoredToken(): string`、`setStoredToken(t: string): void`（localStorage 键 `ragbase-token`）；`apiFetch`/`postSSE` 自动附带 `Authorization`；401 时广播 `ragbase:unauthorized`（Task 4 消费）。

- [ ] **Step 1: 写失败测试**

client.test.ts 追加（node env，先 `vi.stubGlobal('localStorage', {...})`；fetch 用现有 mock 模式）：
- 存了 token → `apiFetch` 发出的 init.headers 含 `Authorization: Bearer <t>`（捕获 fetch 第二参断言）
- 未存 token → headers 无 Authorization 键
- 401 响应 → stub 的 `window.dispatchEvent` 被以 `ragbase:unauthorized` CustomEvent 调用，且抛 ApiError(401)

sse.test.ts 追加：存了 token → postSSE 的 fetch init.headers 含 Authorization。

- [ ] **Step 2: 跑失败**：`npx vitest run` → 新增用例 fail
- [ ] **Step 3: 实现**：client.ts 加 TOKEN_KEY/`getStoredToken`/`setStoredToken`（经 `globalThis.localStorage?.` 访问）、`authHeaders()`；apiFetch 合并 headers；401 时 `typeof window !== 'undefined'` 守卫下 dispatch。sse.ts postSSE 同样合并 `authHeaders()` + 401 dispatch（从 client.ts 导入，勿复制逻辑）
- [ ] **Step 4: 跑绿 + 构建绿**：`npx vitest run` 全绿；`npm run build` 绿

### Task 4: AuthGate 令牌录入弹窗 + 实机验证

**Files:**
- Create: `web/src/components/AuthGate.tsx`
- Modify: `web/src/App.tsx`（AppProviders 内挂一次 `<AuthGate />`）

**Interfaces:**
- Consumes: Task 3 的 401 事件与 `setStoredToken`；AppProviders 里的 queryClient。

- [ ] **Step 1: 实现 AuthGate**：监听 `ragbase:unauthorized` → 打开 antd Modal（Input.Password，标题「需要访问令牌」，说明文案含 401 提示）；确定 → `setStoredToken` → `queryClient.invalidateQueries()` 全量重查 → 关闭；Esc/取消仅关闭。渲染 null 无 UI 痕迹
- [ ] **Step 2: 构建绿**：`npm run build`
- [ ] **Step 3: 实机验证**（后台重启 8900，注意先 Stop-Process python/node 子进程）：
  `python -c "import secrets; print(secrets.token_urlsafe(24))"` 生成令牌 → 写入 config.yaml `api_token` → 重启后端 → curl 矩阵：
  - `GET /api/v1/kb` 无头 → 401；带 `Authorization: Bearer <token>` → 200
  - `GET /health`、`GET /` → 200
  - `POST /api/v1/chat` 无头 → 401（SSE 端点鉴权 Review Focus #1）
- [ ] **Step 4: 浏览器验收留待用户**：首次打开控制台应弹令牌窗，粘贴后数据正常加载

### Task 5: 文档 + 全量回归

**Files:**
- Modify: `config.yaml`（api_token 字段 + 注释；值 = Task 4 生成的验收令牌）
- Modify: `README.md`（配置表加 `api_token` 行；部署小节注明：为空=关闭、轮换需重启、env 优先）

- [ ] **Step 1:** 文档改动完成
- [ ] **Step 2: 全量回归**：`pytest -q` 全绿；`npx vitest run` 全绿；`npm run build` 绿；curl 矩阵复验
- [ ] **Step 3: 交付报告**（改了什么/如何验收/令牌如何轮换）；提交由用户执行
