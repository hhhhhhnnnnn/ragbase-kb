"""KB API 请求/响应 schema。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class KbCreate(BaseModel):
    name: str = Field(pattern=r"^[\w-]+$", min_length=1, max_length=100)
    description: str = ""
    # 缺省 = 服务端 default_embed_model（嵌入模型是部署配置，不对用户暴露选择）
    embed_model: str = ""


class KbUpdate(BaseModel):
    # extra="forbid"：请求体出现 embed_model 等额外字段即 422（建库绑定模型，禁止更新）
    model_config = ConfigDict(extra="forbid")

    description: str


class KbSearchIn(BaseModel):
    # 库内检索（页面搜索框）：query 必填非空；top_k 可选覆盖 settings.chat_top_k
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1)
    top_k: int | None = None


class KbOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    embed_model: str
    create_time: datetime
    # 路由层聚合填充（service.file_counts）；model_validate 后赋值
    file_count: int = 0


class FileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    kb_id: int
    filename: str
    status: str
    chunk_count: int
    error_msg: str | None
    create_time: datetime
    # 注意：没有 path —— 磁盘路径是服务器内部信息，绝不外泄（测试有 "path" not in body 断言）

class ReingestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")   # 传 embed_model 等额外字段 → 422
    chunk_size: int | None = None
    chunk_overlap: int | None = None


# ── M3 会话与消息 ──────────────────────────────────────────


class ConversationCreate(BaseModel):
    kb_name: str | None = None   # None = 闲聊会话（不挂知识库）；给名字则必须已存在，否则 404
    title: str = ""


class ConversationUpdate(BaseModel):
    # 会话绑定知识库变更：提供 kb_name = 换绑/绑定（必须已存在，否则 404）；
    # 显式 null = 解绑（闲聊）；缺省 = 不变。extra=forbid：其余字段 → 422
    model_config = ConfigDict(extra="forbid")

    kb_name: str | None = None


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    kb_id: int | None
    create_time: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    conversation_id: int
    role: str
    content: str
    refs_json: list | None            # assistant 行的引用溯源；user 行为 null
    tool_calls_json: list | None = None   # assistant 行的工具调用账本（M4 暴露）
    create_time: datetime


class ChatIn(BaseModel):
    conversation_id: int
    query: str = Field(min_length=1)          # 空问题直接 422
    # P2：默认知识库问答（全库融合检索）；agent_with_kb 保留在 Literal 里供旧
    # 客户端显式传入后归一（chat() 入口映射），非法值由 Literal → 422
    mode: Literal["rag", "agent", "agent_with_kb"] = "rag"
    top_k: int | None = None                  # 可选覆盖 settings.chat_top_k
    score_threshold: float | None = None      # 可选覆盖；注意别用 or 判断（0.0 合法）
    with_steps: bool = False
    """run-ledger：step_start/step_end 帧开关。gateway/WS 通道恒 True；v1 契约直连
    默认 False——默认帧序列与 v1 逐帧一致（前端零改动纪律）。"""
    tool_mode: Literal["view", "ask", "allow"] | None = None
    """工具权限三档（tool-permission-mode 计划）：None=沿用会话列值；显式值即更新会话列。
    view=不装配任何工具直答；ask=现状（名单审批，默认档）；allow=名单内工具跳过审批直接执行。"""

_TRANSPORTS = Literal["stdio", "sse", "streamable_http"]
class McpConnectionCreate(BaseModel):
    server_name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,50}$")   # 名字要进工具名 mcp_{server}_...
    transport: _TRANSPORTS
    command: str | None = None
    args: list[str] | None = None
    url: str | None = None
    headers: dict[str, str] | None = None
    env: dict[str, str] | None = None
    cwd: str | None = None
    timeout: int = Field(default=30, ge=1)
    enabled: bool = True
    description: str = ""

    @model_validator(mode="after")
    def _check_transport_fields(self):
        if self.transport == "stdio" and not self.command:
            raise ValueError("stdio 传输必须提供 command")
        if self.transport in ("sse", "streamable_http") and not self.url:
            raise ValueError(f"{self.transport} 传输必须提供 url")
        return self


class McpConnectionUpdate(BaseModel):
    # extra="forbid"：传 server_name/transport → 422（改 = 删除重建）
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    url: str | None = None
    command: str | None = None
    args: list[str] | None = None
    env: dict[str, str] | None = None
    headers: dict[str, str] | None = None
    cwd: str | None = None
    timeout: int | None = Field(default=None, ge=1)
    description: str | None = None


class McpConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    server_name: str
    transport: str
    command: str | None
    args_json: list | None      # ← 字段名 = 列名，from_attributes 按 __getattribute__ 取
    url: str | None
    headers_json: dict | None
    env_json: dict | None
    cwd: str | None
    timeout: int
    enabled: bool
    description: str | None


class McpConnectionPublic(BaseModel):
    """普通用户的连接视图（终审 Critical#1）：只暴露"可用性"字段，
    env/headers/command/args/url/cwd 等凭据面一律不出 API。运行时仍直读 DB 行，不受影响。"""
    model_config = ConfigDict(from_attributes=True)

    id: int
    server_name: str
    transport: str
    timeout: int
    enabled: bool
    description: str | None

class ResumeIn(BaseModel):
    conversation_id: int
    decision: Literal["approve","reject"] # 非法值->422(pydantic)


# ── P3 技能（design §5.2）：own 隔离 CRUD；content ≤ 32_000 字符 ──

class SkillCreate(BaseModel):
    name: str = Field(pattern=r"^[\w-]{1,64}$", min_length=1)  # \w 含中文；进 agent 清单与 load_skill 参数
    description: str = Field(default="", max_length=200)       # system 清单里的一行介绍
    content: str = Field(min_length=1, max_length=32_000)      # 技能正文（markdown）
    enabled: bool = True                                       # 终审 I1：创建带初值（对话框开关生效）

class SkillUpdate(BaseModel):
    name: str | None = Field(default=None, pattern=r"^[\w-]{1,64}$")
    description: str | None = Field(default=None, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=32_000)
    enabled: bool | None = None                                # 终审 I1：编辑可改

class SkillEnabledIn(BaseModel):
    enabled: bool

class SkillOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    content: str
    enabled: bool
    create_time: datetime
    update_time: datetime


# ── P4 自定义智能体（design 2026-12-17）：own + admin 共享池 CRUD ──

class AgentCreate(BaseModel):
    name: str = Field(pattern=r"^[\w-]{1,64}$", min_length=1)  # \w 含中文；进深链 URL 与网关参数（禁空格）
    description: str = Field(default="", max_length=200)       # 卡片/欢迎白显示用
    system_prompt: str = Field(default="", max_length=8000)    # 人设提示词；空 = 纯通用行为
    mode: Literal["rag", "agent"] = "agent"
    kb_id: int | None = None                                   # rag 模式新会话初始绑库；null=全库融合
    skill_ids: list[int] = Field(default_factory=list)         # 勾选技能（空=不注入）
    mcp_ids: list[int] | None = None                           # null=全部连接（未配置）；[]=明确不挂
    enabled: bool = True


class AgentUpdate(BaseModel):
    # kb_id/mcp_ids 的显式 null 是合法语义（解绑 / 全部连接）；其余字段显式 null → 路由层 422
    name: str | None = Field(default=None, pattern=r"^[\w-]{1,64}$")
    description: str | None = Field(default=None, max_length=200)
    system_prompt: str | None = Field(default=None, max_length=8000)
    mode: Literal["rag", "agent"] | None = None
    kb_id: int | None = None
    skill_ids: list[int] | None = None
    mcp_ids: list[int] | None = None
    enabled: bool | None = None


class AgentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    name: str
    description: str
    system_prompt: str
    mode: str
    kb_id: int | None
    skill_ids: list[int]
    mcp_ids: list[int] | None
    enabled: bool
    create_time: datetime
    update_time: datetime
    # 渲染辅助字段（路由层 join 计算；悬空引用丢弃）
    kb_name: str | None = None
    skill_names: list[str] = []
    mcp_names: list[str] = []
