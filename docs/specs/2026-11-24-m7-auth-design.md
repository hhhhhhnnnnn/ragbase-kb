# M7 极简鉴权 设计（short design）

日期：2026-11-24　状态：已批准（对话中拍板："先加你说的第一层拦截吧，后续往B方向发展"）

## 意图与为什么

ragbase 转向 B 方向（可部署成品）。鉴权里"贵"的是两件事：default-deny 姿态随端点数复利、
数据归属列随数据量复利。本设计先清掉第一类债：加一层极简单管理员 token 鉴权，让**此后每个新
端点生下来就带锁**。不做多用户（真账号体系是未来里程碑，届时是正常迁移而非重写）。

## 目标 / 非目标 / 反目标

- 目标：`api_token` 非空时，`/api/*` 全部默认拒绝，仅 `Authorization: Bearer <token>` 放行；
  为空时鉴权关闭（本地开发零打扰）；`/health`、静态 SPA、`/docs` 不拦。
- 非目标：用户/角色/多租户、注册登录流程、每用户数据隔离、HTTPS/反代（部署期事项）。
- 反目标：任何旧测试/旧客户端在 token 为空时的行为变化。

## 方案取舍

- **全局依赖 `dependencies=[Depends(verify_api_token)]`（选定）** vs ASGI 中间件：依赖可被
  `dependency_overrides` 在 conftest 一行关掉（152 个旧测试零改动），且天然不覆盖挂载的
  StaticFiles 与 /docs；中间件两样都要手写排除逻辑。
- **空 token = 关闭（选定）** vs 空 token 拒绝启动：本地开发/单机自用是主场景，部署时设
  `RAGBASE_API_TOKEN` 即全量生效；文档写明。
- **常量时间比较 `secrets.compare_digest`（选定）**：防时序侧信道，成本为零。

## 决策细节（builder 所需）

- `Settings.api_token: str = ""`，env `RAGBASE_API_TOKEN` 优先（沿用现有优先级链）。
- `verify_api_token(request)` 放 `app/api/deps.py`（与 get_embedder/get_llm 同层）；
  只拦 `path.startswith("/api/")`；无/错 scheme/错 token 均 401 + `WWW-Authenticate: Bearer`。
- 前端：`localStorage['ragbase-token']`；apiFetch/postSSE 统一附带 header；收到 401 广播
  `ragbase:unauthorized` 事件，App 里 `AuthGate` 弹窗录令牌 → 存储失效重查。
- 令牌轮换需重启进程（settings lru_cache）——写进 README，属预期行为。

## 留给 builder 的

真实令牌值、生成方式（`secrets.token_urlsafe(24)`）、config.yaml/README 文案细节。
