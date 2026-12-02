# M9 多用户（身份 + 隔离）设计

日期：2026-12-01　状态：已批准方向（对话拍板：不可信用户；用户名密码登录页；不做过度防护；JWT；admin 创建用户无开放注册；admin 可见全部）
里程碑形态：M9a 身份层（约 2-3 天）→ M9b 隔离层（约 4-5 天），连做。

## 意图与为什么

B 方向（可部署成品）要交付给**不可信用户**：必须从"单口令共享"升级为"人人有账号、数据互相隔离"。M8 的 alembic 使归属列迁移不再需要删库——这是启动本里程碑的时机依据。防护强度按"够用就好"控制：只保留密码哈希、通用错误提示、JWT 撤销这些底线，不做 OAuth、锁定、限速、RBAC、配额。

## 目标 / 非目标 / 反目标

- 目标：用户名密码登录获得 JWT；全部 `/api/*` 按身份鉴权；普通用户只见自己的 kb / conversation / mcp_connection（file/chunk/message 经父级隔离）；admin 可见全部并可管理用户；`api_token` 保留为 admin 主密钥（脚本旁路）；CLI 引导创建 admin。
- 非目标：开放注册、OAuth/OIDC、防爆破锁定、rate limit、细粒度 RBAC、配额/用量统计、邮箱找回、多 worker 部署形态。
- 反目标：任何未登录请求能看到他人数据（鉴权静默失效即产品失败）。

## 方案取舍

- **JWT（用户拍板）** vs 不透明会话 token vs cookie session：cookie 引入 CSRF 面、curl 不友好；不透明 token 需查库。JWT 按"够用"配置——**撤销短板用 `token_version` 补**：User 表带整型版本列，claims 携带 `ver`，停用用户/重置密码时版本 +1，全体旧 token 即时失效（每请求一次用户行查询的代价，可接受）。
- **密码哈希**：bcrypt（唯一新增密码学依赖；JWT 签名用 PyJWT）。
- **api_token 保留为 admin 主密钥**：映射 admin 身份，保住既有 curl 验收流与 README 示例。

## 已定决策（实现须遵循）

1. **数据模型**（alembic 迁移，M9b）：
   - 新表 `user`：id、username（唯一）、password_hash、is_admin（bool）、token_version（int，默认 0）、disabled（bool，默认 false）；
   - `kb` / `conversation` / `mcp_connection` 增列 `user_id`（FK→user.id，nullable=false；存量数据迁移到引导 admin 名下）；
   - `kb.name` 唯一约束改为 `(name, user_id)` 复合唯一；`mcp_connection.server_name` 同理。
2. **鉴权**：
   - `POST /api/v1/auth/login` {username, password} → `{access_token, token_type:"bearer"}`；错误一律"用户名或密码错误"；JWT claims `{sub:user_id, is_admin, ver, exp}`，HS256，密钥 `config.jwt_secret`（空 = 每次启动随机生成并 warning，即重启全员失效；生产必设），过期默认 7 天（`session_expire_days: 7`）；
   - 全局鉴权依赖升级为 `get_current_user`：api_token（=admin 主密钥）或 JWT 均可通过；停用用户/版本不符 → 401；
   - `GET /api/v1/auth/me` → 当前身份。
3. **admin 用户管理**（仅 admin）：`GET /api/v1/users`、`POST /api/v1/users`（创建：username+password+is_admin）、`PATCH /api/v1/users/{id}`（停用/启用/重置密码/改角色）、停用 = disabled + token_version+1。无开放注册。
4. **CLI 引导**：`python -m app.cli create-admin <username>`（交互输密码或 `--password`）；users 表为空时启动日志提示运行该命令。`api_token` 非空时无须引导即可用 admin 权限。
5. **端点 scoping 规则**：user → 仅 own（kb/conversation/mcp_connection 过滤 user_id；跨 ID 访问一律 404 不暴露存在性）；admin → 全部。写端点自动落 `user_id=current_user.id`。
6. **前端**：AuthGate 升级为登录页（用户名+密码；401/未登录即弹出或跳转）；顶栏当前用户名 + 退出（清除本地 JWT）；admin 多一个用户管理面板（列表/创建/停用/重置密码）；KB/会话/连接列表天然只显示自己可见的（后端已过滤）。会话 token 存 localStorage（沿用现状，XSS 面接受——与 M7 一致）。
7. **测试策略**：全局依赖在 conftest 注入 admin 保旧 171 测试零改动；新增 auth/login/users/scoping 测试族；隔离层用"双用户互查 404"钉死。
8. **依赖增量**：`bcrypt`、`PyJWT`（均轻量、主流维护中）。

## Builder check 裁定（2026-12-01，fresh builder 5 问 5 答）

1. **MCP 连接创建仅限 admin**（Q1）：stdio transport = 在服务器上执行任意命令，不可信用户开放创建即 RCE——与"不过度防护"无关，属底线。规则：`mcp_connection` 为 admin 托管的**共享资源**（user_id=创建者 admin，恒为 admin）；普通用户 `GET /api/v1/mcp` 只读可见可用连接并在 chat 中使用；POST/PUT/DELETE 仅 admin。
2. **鉴权语义收紧**（Q2）：M9 起**恒需登录**——api_token 非空 = admin 主密钥；api_token 为空且无有效登录 = 401 全拦截。M7"空=匿名通行"废止（部署漏配即全裸 admin，撞反目标）。本地开发一次 `create-admin` 即可。
3. **磁盘资产按 kb.id 布局 + 存量幂等迁移**（Q3）：FAISS 目录 `vectorstores_dir/{kb.id}`、上传 `uploads/{kb.id}`（同名库彻底隔离）；启动时把存量 `…/{name}` 目录幂等改名为 `…/{kb.id}`（新库直接落新布局；失败告警不阻断）。
4. **NULL = 系统托管**（Q4）：`user_id` 建为 nullable，**存量行不回填**——NULL 语义即"部署者托管"（admin 可见可管，普通用户永不可见），api_token-only 部署零回填零卡死；新对象一律写当前用户 id。复合唯一 `(name, user_id)` 在 SQLite 下 NULL 互不相斥，NULL 同名多行视为 admin 托管区的待清理项（见 5）。
5. **admin 名寻址规则**（Q5）：路由保持 `{name}` 寻址（前端零破坏）；admin 名寻址命中顺序 = 自己的 → NULL 托管（唯一则命中，多行则 409 提示清理）；普通用户名寻址只命中自己的（跨用户一律 404 不暴露存在性）。KB 响应已含 id，未来 admin 精确操作他人资源再议 id 寻址（不在 M9）。

## 留给 builder 的

迁移细节与字段命名微调、测试文件组织、前端组件拆分、登录页视觉细节（沿用现有深色工程台风格）、错误文案打磨。
