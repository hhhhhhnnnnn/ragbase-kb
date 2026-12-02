# M8 硬化（B 方向第一批）设计

日期：2026-11-24　状态：已批准（对话拍板："先不考虑docker一键部署的，其他没问题"——范围=密钥治理+alembic+质量门禁+小项清账；Docker 无限期延后）

## 意图

B 方向（可部署成品）的第一批工程硬化：让"陌生人拿到代码能安全配置、升级不删库、改完代码有一键门禁"。

## 四个子项与决策

### C. 密钥治理（半天）
- 仓库只跟踪 **`config.example.yaml`**（全字段模板，密钥留空，注释齐全）；
- `.gitignore` 增加 `config.yaml`——**从 index 移除（`git rm --cached config.yaml`）由用户在下次提交时执行**（执行者不碰 git index，用户规则）；用户本地 config.yaml（含真实值）保持原样不动；
- 环境变量优先链已存在（M7 用过），无需代码改动；
- 回归测试钉住"example 与 Settings 字段同步"（example 的键 ⊆ `Settings.model_fields`，且 example 本身可被 Settings 解析、密钥字段为空）；
- README 快速开始改为"复制模板 → 填值"。

### B1. 数据库迁移 alembic（主体）
- 依赖 `alembic>=1.13,<2`；`alembic.ini` + `migrations/` 锚定项目根（迁移脚本属于代码，不随 `root` 数据目录漂移）；
- `env.py`：`target_metadata = Base.metadata`（导入 app.db.models），URL 复用 `_resolve_database_url()`——与运行时**同源**（sqlite 相对 root 解析）；
- baseline 迁移由 `--autogenerate` 生成（6 表：kb / kb_file / kb_chunk / conversation / message / mcp_connection）；
- **启动策略（裁定）**：`init_db()` 三态——
  1. 库文件不存在（全新）→ `create_all` + 程序化 `alembic stamp head`（全新库即最新 schema）；
  2. 库存在且无 `alembic_version` 表（M8 引入前的存量库）→ 打日志 + `stamp head`（存量库 schema 与 baseline 同代；schema 早已损坏的老库仍需手动删库一次，README 注明）；
  3. 库存在且有版本 → `alembic upgrade head`（未来升级零命令）；
  - 降级兜底：alembic 不可用/迁移目录缺失 → 回退裸 `create_all` 并 warning，保证可启动；
- 一致性回归测试：`alembic upgrade head` 建出的表集合与列 == `create_all` 的（防两者漂移）。

### D. 本地质量门禁（小）
- `scripts/check.ps1`：pytest → vitest → build 串行，任一失败即非零退出；README 说明。不做 TDD（配置类脚本），验收=实跑全绿。

### F. 小项清账（小）
- README 部署提示补"curl 带令牌示例"一行（M7 deferred minor）；
- AuthGate 预填令牌打开时 focus+select（M7 deferred minor，组件级，验收=构建绿+浏览器）；
- `main.py.__main__` 过时的 `0.0.0.0:8000` 改为从 `get_settings()` 读 api_host/api_port。

## 目标 / 非目标

- 目标：陌生机器上复制模板即可配置；代码升级后启动即自动迁移；一键全量门禁。
- 非目标：Docker/compose（用户明确延后）、MySQL 生产迁移验证（URI 支持已在，行为待真实场景）、多环境配置分层。

## 风险

- init_db 行为变化波及所有 TestClient 测试（lifespan 触发）——三态逻辑在 tmp sqlite 上开销小，全量回归把关；
- autogenerate 的 baseline 与 models 漂移——一致性测试钉死。
