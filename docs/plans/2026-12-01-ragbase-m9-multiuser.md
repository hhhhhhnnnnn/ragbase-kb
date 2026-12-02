# M9 多用户 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用户名密码登录（JWT）+ admin/user 两级 + 数据隔离；api_token 降格为 admin 主密钥；不可信用户场景"够用就好"。

**Architecture:** `user` 表（bcrypt + token_version 撤销）→ JWT HS256（claims: sub/is_admin/ver/exp）；全局依赖 `get_current_user`（api_token→admin 主密钥 或 JWT→User）；端点 scoping 规则见设计 §已定决策 5 + Builder 裁定 1/5；磁盘资产按 kb.id + 存量幂等改名；NULL user_id = 系统托管。

**Tech Stack:** PyJWT + bcrypt（新依赖）；alembic 迁移 ×2（user 表 → ownership 列）；前端登录页复用 M7 401 广播链路。

**Spec:** docs/specs/2026-12-01-m9-multiuser-design.md（决策权威，含 Builder 裁定 5 条）

## Global Constraints

- 无 commit（用户规则）；台账手动维护；工作树直改（M7/M8 既定裁定）。
- 通用错误文案：登录失败一律"用户名或密码错误"；跨用户访问一律 404（不暴露存在性）。
- 旧 171 测试零改动：conftest 注入 get_current_user → admin 身份（新鉴权测试族独立不 override）。
- 配置新增 `jwt_secret: str = ""`、`session_expire_days: int = 7`；example 同步；jwt_secret 空 = 每启动随机 + warning。
- 前端深色工程台风格延续；localStorage 键沿用 `ragbase-token`（存 JWT）。

## Review Focus

1. JWT 撤销：停用/重置密码后旧 token 必须 401（token_version）→ Task 3 测试钉死。
2. 跨用户泄漏：双用户互查 kb/conversation/mcp 一律 404 → Task 7 矩阵钉死。
3. api_token 双语义：空=需登录；非空=admin 主密钥 → Task 3 测试。
4. 同名 KB 磁盘隔离 + 存量目录幂等改名 → Task 6 测试（两用户同名库互不串 chunk）。
5. MCP CRUD 仅 admin、普通用户只读可用 → Task 7 测试。

---

### Task 1 (M9a): 依赖 + 配置
pip install bcrypt PyJWT；pyproject +`bcrypt`、`PyJWT`；config.py +jwt_secret/session_expire_days（+docstring）；config.example.yaml 同步（test_config sync 测试自动守门）；README 配置表两行。RED：test_config.py 追加 m9 默认值/env 覆盖用例（沿用 M7 模式）。

### Task 2 (M9a): User 模型 + 迁移② + create-admin CLI
models.py +`class User(Base)`（__tablename__="user"：id/username unique/password_hash/is_admin/token_version/disabled）；`alembic revision --autogenerate -m user-table`（RAGBASE_ROOT→空 tmp；核对只新增 user 表）；新增 `app/cli.py`：`create-admin <username> [--password]`（bcrypt 哈希、users 空时提示）；RED→GREEN：tests/test_migrations.py +user 表一致性（TABLES 集合更新）；test_cli（tmp root 下建 admin → 库中可查、重复名报错）。

### Task 3 (M9a): JWT 工具 + get_current_user + /auth 端点
新 `app/auth.py`：`create_access_token(user)`（claims sub/is_admin/ver/exp，secret 空→secrets.token_urlsafe 随机 + 模块级缓存）、`verify_password/hash_password`（bcrypt）、`get_current_user(request)`（api_token 匹配→User(id=0,username="api-token",is_admin=True) 合成对象；否则 JWT→校验/查库核 ver+disabled→401）；main.py 全局依赖换 get_current_user（verify_api_token 删除）；`app/api/auth.py`：POST /auth/login、GET /auth/me；conftest：dependency_overrides[get_current_user]=admin 合成对象。RED（test_auth_v2.py）：登录成功/错密码通用文案/停用用户登录 401；JWT 停用+version bump 后旧 token 401（Review Focus #1）；api_token 空+无 JWT=401、非空=admin（Review Focus #3）；/auth/me 双身份。

### Task 4 (M9a): admin 用户管理 API
`app/api/users.py`：GET/POST /users、PATCH /users/{id}（disabled/password_hash/is_admin；停用=disabled+token_version+1；admin 不可自停用/自降级守卫）；仅 admin（非 admin 403）。RED→GREEN：创建/列表字段（不回 password_hash）/停用+重置密码联动 token_version/守卫/403。

### Task 5 (M9a): 前端登录页
AuthGate→LoginForm（用户名+密码→POST /auth/login→localStorage ragbase-token 存 JWT→invalidateQueries）；401 广播即弹登录；顶栏当前用户名（/auth/me）+ 退出（清 token）；`web/src/api/auth.ts`。构建绿 + 实机验收（Task 8 一并）。

### Task 6 (M9b): ownership 迁移③ + 磁盘布局
迁移③：kb/conversation/mcp_connection +user_id nullable FK；kb.name unique→复合唯一 (name,user_id)（SQLite batch）；mcp_connection.server_name 同理。models.py 同步；新增启动收敛 `_migrate_storage_dirs()`：vectorstores/uploads 存量 `{name}` 目录→`{kb.id}`（幂等：id 目录已存在则跳过+告警）。RED：tests/test_migrations.py 扩展（TABLES 不变但 kb 列含 user_id；同名双库共存）；test_storage_migration（造旧名目录→收敛→id 目录在、旧名消失；幂等再跑）。

### Task 7 (M9b): 端点 scoping
规则：查询一律 `where(user_id==me)`（admin=全量含 NULL）；写端点落 current_user.id；kb 名寻址按裁定 5（自己→NULL 唯一→409）；跨用户 404；mcp CRUD 仅 admin、普通用户只读（裁定 1）。涉及 kb/files/conversations/mcp 路由+services。RED：test_scoping.py 双用户矩阵（Review Focus #2/#5：互查 kb/文件/会话 404、用户 A 建 KB B 不可见、mcp 用户建连 403 只读 200、admin 全见含 NULL、同名双库各建各删互不影响）。conftest 注入改造成 `as_user` 辅助（默认 admin 保旧测试）。

### Task 8 (M9b): 前端可见性收尾 + 全量验收
admin 用户管理面板（列表/创建/停用/重置密码，深色风格）；README 登录流/CLI/create-admin/部署提示更新（api_token 新语义）。全量：check.ps1 绿 + 实机矩阵（create-admin→登录→建 KB→第二用户登录互查 404→api_token 仍 admin→MCP filesystem 用户只读可用）。

### Task 9: 终审（fresh reviewer）+ 单轮修复通道
范围：M9 全部新文件（app/auth.py、cli.py、api/auth.py、users.py、迁移②③、test_auth_v2/test_users/test_scoping/test_cli、前端 auth 相关）。评审焦点=Review Focus 5 条。
