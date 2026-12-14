# 前端知识库两级页 + 用户管理页 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans (inline，本项目既定方式) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 builtin.knowledge 页从上游单库平铺模型改造为 ragbase 多库两级模型（库列表 → 库内文档），路径全对齐 `/api/v1/kb*`；新增 admin 用户管理页对齐 `/api/v1/users`；后端仅补搜索端点与三处小修。

**Architecture:** 后端接口面 M9 已基本就绪，本批只加 `POST /api/v1/kb/{name}/search`、`KbOut.file_count`、`KbCreate.embed_model` 可选化、admin 列表同规则收敛、库名 422、删库物理清理、manifest 两页注册（adminOnly 服务端过滤）。前端 KnowledgePage 单文件两级化重写 + 新增 UsersPage；manifest 页用 `kind:"native"` + `source:"builtin"` 由既有 builtin 注册机制接管，前端 loader/nav 零改动。

**Tech Stack:** FastAPI + SQLAlchemy（后端 TDD）；React 19 + Vite 7 + node:test（前端）；Playwright/requests 脚本 E2E。

**Spec:** docs/superpowers/specs/2026-12-12-frontend-kb-users-pages-design.md（builder 六项裁定已含）

**账本（检查点）:** `.superpowers/sdd/2026-12-12-frontend-kb-users-pages.md/`，每任务完成记一行，Task 12 写终账。

## Global Constraints

- 测试命令：后端 `.\.venv\Scripts\python.exe -m pytest --timeout=60 --timeout-method=thread`；前端 `node scripts/run-tests.mjs`（在 ui/praisonai-ui-frontend）。
- **git commit 由用户统一执行**——任何任务不得执行 `git commit`/`git add`。
- 前端文件一律用 write/edit 工具改（教训：PS Set-Content 损坏 UTF-8）。
- 页面可见文案用**中文**（与 manifest 中文标题、WELCOME_MESSAGE 一致）；代码注释沿上游英文风格 + ragbase 改动处以 `// ragbase:` 标注。
- `embed_model` 不出现在任何前端表单；API 响应不泄露磁盘 path（FileOut 已保证，勿新增暴露）。
- score 语义 = FAISS L2 距离，**越小越相关**；前端相关度显示只用 `similarityPct`（1/(1+d) 视觉归一），不复用上游 `relevance()`。
- rebuild 的 `reingested` = **文件数**（不改 API），toast 文案说"文件"不说"块"。
- 前端改动集中：`src/app-pages/knowledge/`、新建 `src/app-pages/users/`、`src/builtin/appPages.ts`、`src/app-pages/app-pages.test.tsx`、`src/shell/core-purity.test.ts`；不改 `src/sdk/loadPlugins.ts`。
- 改动只在 Task 12 统一构建 + 同步 + 重启 8900；期间 dev 联调用 vite（`AIUI_DEV_BACKEND=http://127.0.0.1:8900`）。

## Review Focus

1. 非 admin 直接访问 `/users` 路由 → 权限空态；nav/⌘K 不出现该页（服务端 manifest 过滤）。测试：Task 10 纯函数 + Task 6 后端测试 + Task 12 E2E。
2. admin 列表与按名操作规则必须一致：admin 看不到普通用户库 → 也不会"列表可见、点开 404"。测试：Task 4 + Task 12 E2E。
3. 相关度方向：score=0 必须显示 100%（最相关），score 越大条越短。测试：Task 7 `similarityPct`。
4. 保留名/超长库名必须 422，绝不 500。测试：Task 5。
5. 删库后 `data/uploads/<kb_id>` 磁盘必须消失。测试：Task 5 + Task 12 E2E。

---

### Task 1: 后端 KB 搜索端点

**Files:**
- Modify: `app/api/schemas.py`（加 `KbSearchIn`）
- Modify: `app/api/kb.py`（加路由）
- Test: `tests/test_kb_api.py`

**Interfaces:**
- Consumes: `retrieval_service.search(session, kb, query, *, embedder, store, top_k=None, score_threshold=None) -> list[RetrievedChunk]`（chunk_id/file_id/filename/content/meta/score）；`scope.resolve_kb(session, name, user)`；deps `get_embedder`/`get_store_factory`（用法同 files.py：`store_factory(kb.id)`）。
- Produces: `POST /api/v1/kb/{name}/search`，body `{"query": str(min1), "top_k": int|null}`（extra=forbid）→ `{"results": [{"chunk_id","file_id","filename","content","score"}]}`（meta 不外传）。

- [ ] **Step 1: 写失败测试**（tests/test_kb_api.py 追加；`client` fixture = admin(id=0) + FakeEmbedder + 真实 Faiss store）

```python
def _search(client, name, body):
    return client.post(f"/api/v1/kb/{name}/search", json=body)

def test_search_returns_hits_with_filename(client):
    CREATE = {"name": "samples", "description": "d", "embed_model": "e"}
    client.post("/api/v1/kb", json=CREATE)
    client.post("/api/v1/kb/samples/files",
                files={"file": ("a.md", "部署文档：使用 docker compose up 启动。".encode(), "text/markdown")})
    r = _search(client, "samples", {"query": "部署"})
    assert r.status_code == 200
    hits = r.json()["results"]
    assert hits and hits[0]["filename"] == "a.md" and isinstance(hits[0]["score"], float)
    assert "meta" not in hits[0] and "path" not in hits[0]

def test_search_empty_kb_returns_empty_list(client):
    client.post("/api/v1/kb", json={"name": "empty", "description": "", "embed_model": "e"})
    assert _search(client, "empty", {"query": "任意"}).json() == {"results": []}

def test_search_ghost_kb_404_and_blank_query_422(client):
    assert _search(client, "ghost", {"query": "x"}).status_code == 404
    client.post("/api/v1/kb", json={"name": "samples", "description": "", "embed_model": "e"})
    assert _search(client, "samples", {"query": ""}).status_code == 422
    assert _search(client, "samples", {"query": "x", "extra": 1}).status_code == 422

def test_search_embedder_failure_502(client):
    # 照 test_files_api.py::test_upload_embedder_failure_502 的 Boom 模式
    ...  # Boom embedder override 后 search → 502，finally 恢复 FakeEmbedder
```

- [ ] **Step 2: 跑测试确认失败** — `pytest tests/test_kb_api.py -v -k search`，预期 404（路由不存在）
- [ ] **Step 3: 实现** — schemas.py 加 `KbSearchIn`（ConfigDict(extra="forbid")，query: Field(min_length=1)，top_k: int | None = None）；kb.py 加路由（实现要点见 Interfaces；`except EmbeddingError → 502 _detail(exc)`，与 rebuild 同款）
- [ ] **Step 4: 跑测试确认通过** — `pytest tests/test_kb_api.py -v`
- [ ] *commit 由用户统一执行*

### Task 2: 后端 embed_model 可选化

**Files:**
- Modify: `app/api/schemas.py`（KbCreate.embed_model 默认值）
- Modify: `app/api/kb.py`（create_kb 路由填默认）
- Test: `tests/test_kb_api.py`

**Interfaces:**
- Produces: `KbCreate.embed_model: str = ""`；缺省/空串 → `get_settings().default_embed_model`（conftest 隔离 yaml 后内置默认 = `"bge-large-zh-v1.5"`）。显式传入行为不变；`kb_service.create_kb` 签名不动。

- [ ] **Step 1: 写失败测试**

```python
def test_create_kb_without_embed_model_uses_default(client):
    r = client.post("/api/v1/kb", json={"name": "auto", "description": "d"})
    assert r.status_code == 200 and r.json()["embed_model"] == "bge-large-zh-v1.5"
```

- [ ] **Step 2: 跑失败**（422，embed_model 必填）
- [ ] **Step 3: 实现**（schemas 默认 `""`；路由 `embed_model=body.embed_model or get_settings().default_embed_model`，import get_settings）
- [ ] **Step 4: 跑过**（既有 test_kb_crud_flow 显式传 embed_model 的断言不变）
- [ ] *commit 由用户统一执行*

### Task 3: 后端 KbOut.file_count

**Files:**
- Modify: `app/api/schemas.py`（KbOut 加字段）
- Modify: `app/services/kb_service.py`（加 `file_counts`）
- Modify: `app/api/kb.py`（list/get 填充）
- Test: `tests/test_kb_api.py`

**Interfaces:**
- Produces: `kb_service.file_counts(session, kb_ids: Iterable[int]) -> dict[int, int]`（一条 group by）；`KbOut.file_count: int = 0`。路由：`out = KbOut.model_validate(kb); out.file_count = counts.get(kb.id, 0)`。

- [ ] **Step 1: 写失败测试**

```python
def test_kb_file_count_in_list_and_get(client):
    client.post("/api/v1/kb", json=CREATE_BODY)
    assert client.get("/api/v1/kb").json()[0]["file_count"] == 0
    fid = client.post("/api/v1/kb/samples/files",
                      files={"file": ("a.md", "内容".encode(), "text/markdown")}).json()["id"]
    assert client.get("/api/v1/kb/samples").json()["file_count"] == 1
    assert client.get("/api/v1/kb").json()[0]["file_count"] == 1
    client.delete(f"/api/v1/kb/samples/files/{fid}")
    assert client.get("/api/v1/kb").json()[0]["file_count"] == 0
```

- [ ] **Step 2: 跑失败**（KeyError/断言失败：无 file_count 字段）
- [ ] **Step 3: 实现**（要点：select(KBFile.kb_id, func.count(KBFile.id)).where(...).group_by(KBFile.kb_id)；list 一次聚合、get 单查；两个库列表行都要有）
- [ ] **Step 4: 跑过**
- [ ] *commit 由用户统一执行*

### Task 4: 后端 admin 列表同规则收敛

**Files:**
- Modify: `app/services/kb_service.py:42-46`（list_kbs）
- Test: `tests/test_kb_service.py`

**Interfaces:**
- Produces: admin 列表 = `user_id == principal.id` 或 `user_id == 0`（托管）；普通用户 = 仅自己；principal=None 不变（返回全量，服务内部用）。语义变更依据：设计 §4.1-6（用户裁定 a）。

- [ ] **Step 1: 写失败测试**（tests/test_kb_service.py 追加）

```python
def test_list_kbs_admin_sees_own_and_hosted_only(session):
    session.add(KB(name="hosted", description="", embed_model="e", user_id=0))
    session.add(KB(name="mine", description="", embed_model="e", user_id=2))
    session.add(KB(name="bobs", description="", embed_model="e", user_id=1))
    session.commit()
    admin = [k.name for k in kbs.list_kbs(session, Principal(id=2, username="a", is_admin=True))]
    assert sorted(admin) == ["hosted", "mine"]
    bob = [k.name for k in kbs.list_kbs(session, Principal(id=1, username="b", is_admin=False))]
    assert bob == ["bobs"]
```

- [ ] **Step 2: 跑失败**（admin 现在全量，含 "bobs"）
- [ ] **Step 3: 实现**（admin 分支过滤 `r.user_id in (principal.id, 0)`；同时 grep 全仓测试里断言"admin 见全量"的旧断言并按新规则更新——语义变更已裁定）
- [ ] **Step 4: 跑过** — `pytest tests/test_kb_service.py tests/test_kb_api.py tests/test_files_api.py -v`
- [ ] *commit 由用户统一执行*

### Task 5: 后端 库名 422 + 删库 uploads 物理清理

**Files:**
- Modify: `app/api/kb.py`（create_kb 捕 ValueError → 422）
- Modify: `app/services/kb_service.py`（delete_kb_obj 清 uploads_dir）
- Test: `tests/test_kb_api.py`

**Interfaces:**
- Produces: `POST /api/v1/kb` 对保留名（con/com1…/lpt9 等，pydantic pattern 放行的）与 >50 字符名 → 422 + detail 原因；`DELETE /api/v1/kb/{name}` 后 `settings.uploads_dir / str(kb.id)` 目录不存在（ignore_errors=True，与现有 vectorstores 清理同款）。

- [ ] **Step 1: 写失败测试**

```python
def test_create_kb_reserved_and_overlong_name_422(client):
    assert client.post("/api/v1/kb", json={**CREATE_BODY, "name": "con"}).status_code == 422
    assert client.post("/api/v1/kb", json={**CREATE_BODY, "name": "a" * 51}).status_code == 422

def test_delete_kb_removes_uploads_dir(client, settings):
    kb_id = client.post("/api/v1/kb", json=CREATE_BODY).json()["id"]
    client.post("/api/v1/kb/samples/files", files={"file": ("a.md", "内容".encode(), "text/markdown")})
    assert (settings.uploads_dir / str(kb_id)).exists()
    client.delete("/api/v1/kb/samples")
    assert not (settings.uploads_dir / str(kb_id)).exists()
```

- [ ] **Step 2: 跑失败**（500 与目录残留）
- [ ] **Step 3: 实现**（kb.py：`except ValueError as exc: raise HTTPException(status_code=422, detail=str(exc))`，与 KbExistsError 分开捕；kb_service：uploads_dir/str(kb.id) 加入现有清理循环）
- [ ] **Step 4: 跑过**
- [ ] *commit 由用户统一执行*

### Task 6: manifest 两页 + adminOnly 服务端过滤

**Files:**
- Modify: `app/aiui/manifests.py`（_KNOWLEDGE_PAGE/_USERS_PAGE + MANIFEST）
- Modify: `app/aiui/ui_routes.py`（shell_manifest 过滤 + pages_registry 挂依赖过滤）
- Test: `tests/api/test_aiui_gateway.py`（manifest 断言所在文件，28/53 行附近）

**Interfaces:**
- Produces: `_KNOWLEDGE_PAGE = {"id":"knowledge","title":"知识库","icon":"📚","group":"知识","order":5,"description":"知识库与文档管理","kind":"native","source":"builtin"}`；`_USERS_PAGE = {"id":"users","title":"用户管理","icon":"👥","group":"管理","order":9,"description":"账号与权限管理","kind":"native","source":"builtin","adminOnly": True}`。`shell_manifest(user)` 返回 `{**MANIFEST, "pages": [p for p in MANIFEST["pages"] if not p.get("adminOnly") or user.is_admin]}`；`pages_registry` 挂 `get_current_user` + 同规则（签名改为带 user 参数）。
- 注意：`kind:"native"` 不进 loadPlugins（只 import `kind:"react"`），builtin 按 id 注册接管——**不要**用 "react"。

- [ ] **Step 1: 写失败测试**

```python
def test_manifest_admin_sees_users_page(r admin-client):      # 既有 aiui_client 若为 admin 直接用
    pages = {p["id"] for p in r.json()["pages"]}
    assert {"chat", "knowledge", "users"} <= pages

def test_manifest_non_admin_has_no_users_page(<非 admin 客户端>):
    # 照 tests/test_users_api.py 或 aiui 系 fixture 的普通用户登录模式构造；
    pages = {p["id"]: p for p in r.json()["pages"]}
    assert "users" not in pages and "knowledge" in pages
    assert all("adminOnly" not in p for p in pages.values())
    pr = <非 admin>.get("/api/pages")
    assert "users" not in {p["id"] for p in pr.json()}
```

- [ ] **Step 2: 跑失败**（manifest 只有 chat；/api/pages 未认证也 200 且含 users）
- [ ] **Step 3: 实现**（注意 ui_routes.py:97 pages_registry 现无认证——加 `user: Principal = Depends(get_current_user)`；既有断言"pages 只有 chat"的测试同步更新）
- [ ] **Step 4: 跑过** — `pytest tests/api -v`
- [ ] *commit 由用户统一执行*

### Task 7: 前端 knowledge model 纯函数

**Files:**
- Modify: `ui/praisonai-ui-frontend/src/app-pages/knowledge/model.ts`（**只加新函数**，旧函数 Task 11 删）
- Test: `ui/praisonai-ui-frontend/src/app-pages/app-pages.test.tsx`（追加测试段）

**Interfaces:**
- Consumes: `toMs` from `../shared`；`ListSort` type。
- Produces（后续任务按这些名字/形状用）:

```ts
export interface KbRow { id: number; name: string; description: string; embedModel: string; fileCount: number; created: number }
export function kbRows(body: unknown): KbRow[]                       // GET /api/v1/kb（数组或 {kbs:[…]} 都容）
export interface FileRow { id: number; filename: string; status: string; statusLabel: string; failed: boolean; chunks: number; error: string | null; created: number }
export function fileRows(body: unknown): FileRow[]                   // GET /api/v1/kb/{name}/files
export function fileStatus(status: string): { label: string; tone: 'ok' | 'warn' | 'bad' | 'idle' }
// 映射：success→已索引/ok；failed→索引失败/bad；processing→索引中/warn；pending→等待索引/idle；未知→原样/idle
export interface Hit { chunkId: number; fileId: number; filename: string; content: string; score: number }
export function searchHits(body: unknown): Hit[]                     // POST …/search → {results:[…]}
export function similarityPct(score: number | null): number | null   // L2 距离：Math.round(100 / (1 + score))；null/负→null
export function sortRows(rows: readonly KbRow[], sort: ListSort): KbRow[]  // keys: name/description/files/created（新 KEY 表，覆盖旧版）
```

- [ ] **Step 1: 写失败测试**（app-pages.test.tsx 追加，样例断言）

```ts
import { kbRows, fileRows, fileStatus, searchHits, similarityPct } from './knowledge/model'
const NOW = Date.parse('2026-11-15T12:00:00Z')

test('knowledge: kb rows from /api/v1/kb with file counts', () => {
  const rows = kbRows([{ id: 1, name: 'samples', description: 'd', embed_model: 'bge', file_count: 3, create_time: '2026-11-15T12:00:00Z' }])
  assert.deepEqual(rows.map((r) => [r.name, r.fileCount, r.embedModel, r.created]), [['samples', 3, 'bge', NOW]])
})
test('knowledge: file rows carry the status in words and the error line', () => {
  const [row] = fileRows([{ id: 1, filename: 'a.md', status: 'failed', chunk_count: 0, error_msg: 'api down', create_time: '2026-11-15T12:00:00Z' }])
  assert.deepEqual([row.statusLabel, row.failed, row.error, row.chunks], ['索引失败', true, 'api down', 0])
  assert.equal(fileStatus('success').label, '已索引')
  assert.deepEqual(fileStatus('mystery'), { label: 'mystery', tone: 'idle' }, '未知状态原样显示，不编词')
})
test('knowledge: similarity reads an L2 distance, smaller is more relevant', () => {
  assert.equal(similarityPct(0), 100)
  assert.ok(similarityPct(2)! < similarityPct(1)!)
  assert.equal(similarityPct(null), null)
})
test('knowledge: search hits keep filename and content', () => {
  const [hit] = searchHits({ results: [{ chunk_id: 7, file_id: 2, filename: 'a.md', content: '正文', score: 0.42 }] })
  assert.deepEqual([hit.chunkId, hit.fileId, hit.filename, hit.content, hit.score], [7, 2, 'a.md', '正文', 0.42])
})
```

（Step 1 写测试时把 `mystery` 断言定为：`fileStatus('mystery')` 返回 `{ label: 'mystery', tone: 'idle' }`。）
- [ ] **Step 2: 跑失败** — `node scripts/run-tests.mjs`（或 bundle 后 node --test），新函数不存在
- [ ] **Step 3: 实现**（纯函数，容错风格照旧文件：obj/str 助手已有；`searchHits` 容 `{results}` 与裸数组；`kbRows` 容数组与 `{items}`）
- [ ] **Step 4: 跑过**（既有知识库旧测试仍绿——旧函数未动）
- [ ] *commit 由用户统一执行*

### Task 8: KnowledgePage 两级化主体

**Files:**
- Modify: `ui/praisonai-ui-frontend/src/app-pages/knowledge/KnowledgePage.tsx`（重写主体，单文件一次成型）
- Test: `ui/praisonai-ui-frontend/src/app-pages/app-pages.test.tsx`（knowledge 渲染断言段更新）

**Interfaces:**
- Consumes: Task 7 全部函数；既有组件 `ListDetail/ListColumn/ListSort`、`Facts/TemplateSearch`、`Modal/ModalActions`、`DropdownMenu*`、`Button/Input/Progress/Skeleton/Spinner`、`notify`、`fetchJson`、`useJson/useNow/ago/fullTime/inLayoutOnly`（均照旧 import）；`Marked/StateBlock/Relevance` 本文件组件保留。
- Produces: 页面状态机 `view: { mode: 'list' } | { mode: 'kb'; kb: KbRow }`；narrow 下 `mode:'kb'` 即 data-drill。所有请求路径：

| 动作 | 调用 |
|---|---|
| 库列表 | `GET /api/v1/kb`（useJson，30s 轮询去掉——管理页静态些，仅手动 refresh） |
| 建库 | `POST /api/v1/kb {name, description}`；409→"知识库已存在"；422→detail 原文 |
| 文档列表 | `GET /api/v1/kb/{name}/files`（useJson） |
| 上传 | `POST /api/v1/kb/{name}/files`（multipart，逐个；改造 useUploads：去掉 index_to_knowledge/attachments 链路） |
| 删文档 | `DELETE /api/v1/kb/{name}/files/{id}`（确认） |
| 重新嵌入 | `POST /api/v1/kb/{name}/files/{id}/reingest`（成功 notify "已重新索引"） |
| 改描述 | `PUT /api/v1/kb/{name} {description}` |
| 重建索引 | `POST /api/v1/kb/{name}/rebuild` → notify `已重建 {reingested} 个文件的索引` |
| 删库 | `DELETE /api/v1/kb/{name}`（确认文案："知识库「{name}」及其全部文档与索引将被删除，不可恢复。"→ 回列表视图） |

**页面结构（要点，不抄全文）：**

- 列表视图：`data-aiui-app-page="knowledge"`；ListDetail 列 = 名称（BookOpen 图标块）/描述/文档数（tabular-nums）/创建时间（ago+fullTime）；toolbar = `新建知识库` 按钮（Plus）；空态 StateBlock "还没有知识库" + 引导文案"新建一个知识库，再上传文档，对话时即可检索引用。"；骨架行 6 条；错误态 + 重试。
- kb 视图：toolbar = 返回按钮（ChevronLeft"全部知识库"，narrow 下由 detail 机制回退）+ `上传文档` + more 菜单（编辑描述/重建索引/删除知识库，删除项 destructive）；ListDetail 列 = 文件名（FileText）/状态（fileStatus label，Pill tone）/块数/时间；failed 行副行显示 error；上传 Modal 复用现有 dropzone + jobs 进度（JOB_LABEL 改 {queued:'排队中', uploading:'索引中', done:'已添加', failed:'失败'}）；文档 detail（Facts：类型/状态/块数/上传时间 + 删除按钮）。
- **删除**：StatStrip、旧搜索 effect、`/api/knowledge*`、`/api/chat/attachments`、AddDialog 文本分支、askClear 全部移除（搜索 Task 9 回来）。
- 页面文案全中文（Review Focus 无关项，见 Global Constraints）。

- [ ] **Step 1: 更新渲染断言测试（先红）**

```ts
test('knowledge: the two-level list draws with no server data yet', () => {
  registerLayout('test-frame', { title: 'Test' }, () => null)
  activateLayout('test-frame')
  const k = html(KnowledgePage, 'knowledge')
  assert.match(k, /data-aiui-app-page="knowledge"/)
  assert.match(k, /新建知识库/)
  assert.match(k, /data-slot="skeleton"/, 'a skeleton while the first read is out')
  assert.doesNotMatch(k, /Add knowledge|Search knowledge/, 'upstream copy is gone')
})
```
（既有 368-371 行旧断言替换为本段；335-343 经典回退循环保持不变。）

- [ ] **Step 2: 跑失败**（新断言不满足）
- [ ] **Step 3: 重写 KnowledgePage**（结构要点如上；model import 换 Task 7 新函数；保留 `inLayoutOnly` 默认导出）
- [ ] **Step 4: 跑过** — `node scripts/run-tests.mjs`
- [ ] **Step 5: dev 冒烟（可选但推荐）** — vite `AIUI_DEV_BACKEND=http://127.0.0.1:8900` 起 dev，浏览器过 `/knowledge` 列表空态/建库 Modal 打开（8900 在跑旧后端也无妨，manifest 未挂页面前直接 URL 访问）
- [ ] *commit 由用户统一执行*

### Task 9: 库内搜索

**Files:**
- Modify: `ui/praisonai-ui-frontend/src/app-pages/knowledge/KnowledgePage.tsx`
- Test: `ui/praisonai-ui-frontend/src/app-pages/app-pages.test.tsx`

**Interfaces:**
- Consumes: `POST /api/v1/kb/{name}/search {query}` → Task 7 `searchHits`；`snippet(content, query)` + `Marked` + `similarityPct` + `Relevance`。
- Produces: kb 视图 toolbar 搜索框（`TemplateSearch`，placeholder `在知识库内搜索`，shortcut `/`）；防抖 300ms；有 query 时列表区显示命中（列 = 文件名 + 片段 + 相关度条），footer `N 个结果 · 清除搜索`；清空回文档列表；错误/加载态复用 StateBlock/Spinner 模式。

- [ ] **Step 1: 写失败测试**

```ts
// SSR：搜索框只在 kb 视图出现，SSR（list 态）断言不存在
assert.doesNotMatch(k, /在知识库内搜索/)
// model 级：snippet+similarityPct 组合已由 Task 7 覆盖；此处补 SSR 的空态文案不出现即可
```

- [ ] **Step 2: 跑失败**（搜索框尚不存在——此任务断言有限，主要为防回归）
- [ ] **Step 3: 实现**（照旧页面 search effect 的防抖/live 标志模式；`fetchJson('/api/v1/kb/' + kb.name + '/search', { body: { query } })`）
- [ ] **Step 4: 跑过**
- [ ] *commit 由用户统一执行*

### Task 10: UsersPage

**Files:**
- Create: `ui/praisonai-ui-frontend/src/app-pages/users/model.ts`
- Create: `ui/praisonai-ui-frontend/src/app-pages/users/UsersPage.tsx`
- Modify: `ui/praisonai-ui-frontend/src/builtin/appPages.ts`（注册）
- Test: `ui/praisonai-ui-frontend/src/app-pages/app-pages.test.tsx`（并入，与其它页一致）
- Modify: `ui/praisonai-ui-frontend/src/builtin/builtin.test.ts:41`（builtin 名单断言加 `'builtin.users'`）
- Modify: `ui/praisonai-ui-frontend/src/shell/core-purity.test.ts:34`（白名单加 `'users'`）

**Interfaces:**
- Consumes: `GET /api/v1/users`（admin 403 语义）；`PATCH /api/v1/users/{id} {disabled?|password?|is_admin?}`；`POST /api/v1/users {username,password,is_admin}`（409 重名）；`GET /api/auth/status → {authenticated, username, is_admin}`；ListDetail/Modal/DropdownMenu/Button/Input/StateBlock 模式同 knowledge。
- Produces:

```ts
export interface UserRow { id: number; username: string; isAdmin: boolean; disabled: boolean; created: number }
export function userRows(body: unknown): UserRow[]
export function needsAdminGate(status: unknown): boolean   // !(authenticated === true && is_admin === true) → true
export function pwTooLong(password: string): boolean       // new TextEncoder().encode(pw).length > 72
```

**页面要点：** `data-aiui-app-page="users"`；gate 打开时 StateBlock（CircleAlert，"需要管理员权限"，"此页面仅管理员可见。"）；表格列 = 用户名/管理员（Pill）/状态（正常·Pill ok｜已停用·Pill bad）/创建时间；行操作菜单 = 停用/启用、重置密码（Modal，type="password"）、设为管理员/取消管理员——**当前登录用户自己那行（`/api/auth/status` 的 username 匹配）禁用停用与取消管理员两项**；建号 Modal = 用户名（maxLength 50）+ 密码（type="password"，`pwTooLong` 时禁用提交并提示"密码过长（UTF-8 超 72 字节）"）+ 管理员开关（components/ui 现有 checkbox/switch 组件，存在哪个用哪个）；操作成功 notify，失败把 4xx detail 原文显示。

- [ ] **Step 1: 写失败测试**（app-pages.test.tsx：model 三函数断言 + 注册名单断言补 `['builtin.users','users']`（312-322 行列表）+ SSR：`html(UsersPage,'users')` 匹配 `data-aiui-app-page="users"` 与骨架；`builtin.test.ts:41` 名单断言补 `'builtin.users'`；core-purity 白名单断言若失败照改）
- [ ] **Step 2: 跑失败**
- [ ] **Step 3: 实现**（model → 页面 → appPages.ts 注册行加在 builtin.knowledge 之后）
- [ ] **Step 4: 跑过** — `node scripts/run-tests.mjs`
- [ ] *commit 由用户统一执行*

### Task 11: 清理旧 model + 全量回归

**Files:**
- Modify: `ui/praisonai-ui-frontend/src/app-pages/knowledge/model.ts`（删旧导出）
- Modify: `ui/praisonai-ui-frontend/src/app-pages/app-pages.test.tsx`（删旧知识库测试段，换 Task 7/8/9 已加段落——确认无重复）
- Modify: `ui/praisonai-ui-frontend/dev/mock-guide.md`（补一节：ragbase 已改用 `/api/v1/kb*`，`/api/knowledge*` 端点清单段标注历史 mock 专用，避免另一进程按旧契约 mock）

- [ ] **Step 1: 删旧导出** — `KnowledgeRow/knowledgeRows/storeStatus/uploadError/relevance/旧 sortRows KEY 表`；全仓 grep `knowledgeRows|storeStatus|uploadError|relevance(` 确认无残留引用（`formatBytes/marked/snippet/fileType/toMs` 保留）
- [ ] **Step 2: 前端全量** — `node scripts/run-tests.mjs` 全绿
- [ ] **Step 3: 后端全量** — `.\.venv\Scripts\python.exe -m pytest --timeout=60 --timeout-method=thread` 全绿（重点：test_kb_api/test_files_api/test_kb_service/test_config/tests/api）
- [ ] *commit 由用户统一执行*

### Task 12: 构建 + 同步 + E2E 验收

**Files:**
- Create: `.superpowers/sdd/2026-12-12-frontend-kb-users-pages.md/e2e_kb_users_check.py`（仿 e2e_login_check.py：requests，登录 admin/admin 拿 JWT；普通用户 bob 动态建/停用）
- Modify: `.superpowers/sdd/2026-12-12-frontend-kb-users-pages.md/`（账本终账）

- [ ] **Step 1: 构建+同步** — `npm run build` → `.\.venv\Scripts\python.exe scripts\sync_aiui_ui.py` → 重启 8900（`.\.venv\Scripts\python.exe scripts\run_server.py`，后台；先杀旧实例）
- [ ] **Step 2: 写 E2E 脚本**（设计 §5 验收 8-11 对应断言）：

```python
# 断言清单（全部走 http://127.0.0.1:8900 + JWT）
#  1 admin 登录 → manifest 含 knowledge+users；bob 登录 → manifest 无 users、无 adminOnly 字段
#  2 admin 建库（不带 embed_model）→ embed_model == bge-large-zh-v1.5，file_count==0
#  3 上传 .md → status success、file_count==1、uploads 目录存在
#  4 search "部署" → results 非空含 filename
#  5 reingest → success；rebuild → {"ok":true,"reingested":1}
#  6 删库 → 404；uploads/<kb_id> 目录消失（服务器本地路径检查项单独列出，脚本在服务器同机运行）
#  7 admin 列表不含 bob 的库（bob 建库后 admin GET /api/v1/kb 无该名）；bob 可见自己的
#  8 admin 建 bob → bob 登录成功；admin PATCH bob disabled=true → bob 旧 JWT 立即 401；重置密码 → 新密可登
#  9 admin 自停用 → 409；bob PATCH 任意用户 → 403
# 10 bob GET /api/v1/users → 403
# 11 （浏览器项，脚本外人工/截图）非 admin nav 无"用户管理"；/users 直达见权限空态
```

- [ ] **Step 3: 跑 E2E** — 11 条全过；失败回到对应任务修复
- [ ] **Step 4: 浏览器验收**（8900 无 vite）：admin 登录 → 知识库页建库/上传/搜索截图；用户管理页建号/停用截图；bob 登录 nav 断言截图（chrome_* 或 oil_ui_shoot 均可，存 `.superpowers/sdd/2026-12-12-frontend-kb-users-pages.md/`）
- [ ] **Step 5: 终审** — 按既定约定派 fresh reviewer（subagent_codex）全分支审查，修复通道处理发现项
- [ ] **Step 6: 账本终账 + 提示用户 commit**
