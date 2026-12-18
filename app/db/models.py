"""七张领域表，表名与列名见设计文档 §6；时间字段统一 *_time 后缀。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, SmallInteger, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class User(Base):
    """M9 用户：bcrypt 密码哈希 + token_version（停用/重置密码时 +1 使全体 JWT 失效）。"""

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    is_admin: Mapped[bool] = mapped_column(default=False)
    token_version: Mapped[int] = mapped_column(default=0)
    disabled: Mapped[bool] = mapped_column(default=False)
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class KB(Base):
    __tablename__ = "kb"
    # M9：KB 名"每用户唯一"（NULL=系统托管，SQLite 下 NULL 互不相斥，多行视为待清理项）
    __table_args__ = (UniqueConstraint("name", "user_id", name="uq_kb_name_user"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100))
    # 0 = 系统托管（部署者/主密钥资产）；非 0 = 归属用户。不用 FK 以保证复合唯一对 0 强制生效
    user_id: Mapped[int] = mapped_column(default=0)
    description: Mapped[str] = mapped_column(Text, default="")
    embed_model: Mapped[str] = mapped_column(String(100))
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class KBFile(Base):
    __tablename__ = "kb_file"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    kb_id: Mapped[int] = mapped_column(ForeignKey("kb.id"))
    filename: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    chunk_count: Mapped[int] = mapped_column(default=0)
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())
    error_msg: Mapped[str | None] =mapped_column(Text,nullable=True)



class KBChunk(Base):
    __tablename__ = "kb_chunk"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("kb_file.id"))
    kb_id: Mapped[int] = mapped_column(ForeignKey("kb.id"))
    chunk_index: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    meta_json: Mapped[dict] = mapped_column(JSON, default=dict)


class Conversation(Base):
    __tablename__ = "conversation"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    kb_id: Mapped[int | None] = mapped_column(ForeignKey("kb.id"), nullable=True)
    user_id: Mapped[int] = mapped_column(default=0)  # 0 = 系统托管
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)  # M10a 滚动摘要（压缩早轮次的结论）
    # 工具权限三档模式（tool-permission-mode 计划）：'ask'(默认=现状审批) | 'allow'(名单直接执行) | 'view'(不装配任何工具)；
    # 模式真源在本列——请求显式携带 tool_mode 时更新（chat()），未携带沿用现值
    tool_mode: Mapped[str] = mapped_column(String(16), default="ask", server_default="ask")
    # P4：绑定的自定义智能体（agent_definitions.id，无 FK）；null = 通用对话。
    # 新建会话时由网关写一次（不随请求漂移）；悬空/停用回落通用对话。
    agent_id: Mapped[int | None] = mapped_column(nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class Message(Base):
    __tablename__ = "message"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversation.id"))
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    tool_calls_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    refs_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    attachments_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # P1：聊天附件元数据 [{attachment_id,name,content_type}]
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class AiuiAttachment(Base):
    """M10c-P1 聊天附件上传记录：内容落 data/attachments/，元数据入库供注入与溯源。
    user_id：上传者（终审 C3 归属——普通用户仅可注入本人附件；0=admin/系统）。"""

    __tablename__ = "aiui_attachments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(default=0)
    path: Mapped[str] = mapped_column(String(500))
    user_id: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class MCPConnection(Base):
    __tablename__ = "mcp_connection"
    # M9 裁定：连接为 admin 托管的共享资源——user_id 恒为创建者 admin；server_name 每用户唯一
    __table_args__ = (UniqueConstraint("server_name", "user_id", name="uq_mcp_server_user"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    server_name: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[int] = mapped_column(default=0)  # 0 = 系统托管（admin 托管共享连接）
    transport: Mapped[str] = mapped_column(String(20))
    command: Mapped[str | None] = mapped_column(String(255), nullable=True)
    args_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    headers_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    env_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cwd: Mapped[str | None] = mapped_column(String(255), nullable=True)
    timeout: Mapped[int] = mapped_column(default=30)
    enabled: Mapped[bool] = mapped_column(default=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class Skill(Base):
    """P3 技能指令包：agent 两段式注入的「可管理知识」——system 只注入清单
    （name+description），模型经 load_skill 工具按需加载 content 全文。

    user_id 无 FK（项目统一模式）：0 = 系统托管池（api_token 免登录通道）；
    非 0 归属创建者，own 隔离由 API 层保证。content ≤ 32_000 字符（API 校验）。"""

    __tablename__ = "skills"
    __table_args__ = (UniqueConstraint("name", "user_id", name="uq_skill_name_user"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(default=0)  # 0 = 系统托管（api_token 共享池）
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(default=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())
    update_time: Mapped[datetime] = mapped_column(DateTime, default=func.now(), onupdate=func.now())


class AgentDefinition(Base):
    """P4 自定义智能体：把知识库（素材）/MCP 连接（工具）/技能（方法论）组合成
    用户可定义的角色——persona 提示词 + 模式 + 绑库 + 技能勾选 + MCP 连接勾选。

    user_id 无 FK（项目统一模式）：0 = admin 共享池；非 0 归属创建者，own 隔离由
    API 层保证。名称进深链 URL 与网关参数（API 校验 `^[\w-]{1,64}$` 禁空格）；
    (user_id, name) 复合唯一。kb_id/skill_ids/mcp_ids 是 def 作者视角的引用
    （随 agent 分发，运行时按引用行现状解析）：悬空引用由既有自愈路径兜底
    （load_skill miss 引导文本 / open_bundle 跳过）。mcp_ids 语义：null=全部连接
    （未配置），[]=明确不挂任何 MCP。"""

    __tablename__ = "agent_definitions"
    __table_args__ = (UniqueConstraint("name", "user_id", name="uq_agent_name_user"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(default=0)  # 0 = 系统托管（admin 共享池）
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(200), default="")
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(String(10), default="agent")  # 'rag' | 'agent'
    kb_id: Mapped[int | None] = mapped_column(nullable=True)  # rag 模式新会话初始绑库；null=全库融合
    skill_ids: Mapped[list] = mapped_column(JSON, default=list)  # 勾选的技能 id 列表（空=不注入）
    mcp_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())
    update_time: Mapped[datetime] = mapped_column(DateTime, default=func.now(), onupdate=func.now())


class AiuiSessionMap(Base):
    """M10c PraisonAIUI 前端会话桥接：客户端 UUID → ragbase conversation.id 映射（只增表）。

    同一 uuid 恒命中同一会话；会话被删后映射行同步清理（防悬空），若删除前已产生
    悬空（历史遗留），resolve_or_create 兜底复活为新会话并重绑本行。"""

    __tablename__ = "aiui_session_map"

    uuid: Mapped[str] = mapped_column(String(64), primary_key=True)
    conversation_id: Mapped[int | None] = mapped_column(nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class AiuiFeedback(Base):
    """M10c-P1 前端消息反馈持久化：(session_id, message_id) 为前端本地标识
    （流式回复不经后端 message.id——见计划 Task 8 裁定），value 1=赞 / -1=踩。"""

    __tablename__ = "aiui_feedback"

    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[int] = mapped_column(SmallInteger)
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class Run(Base):
    """Run 台账（run-ledger 设计 2026-12-16）：每次 agent 执行的元数据登记。

    id = wire run_id（uuid4().hex，三通道共享）；status 词表 = 前端 RunStatus
    五值（running/waiting/completed/failed/cancelled——审批暂停=waiting）。
    user_id 无 FK（项目统一模式）：0 = 系统托管/api_token 免登录通道。
    events_json：终态时落库的非 token wire 事件（截 64KB），供 RunDetail 时间线。
    """

    __tablename__ = "run"
    __table_args__ = (Index("ix_run_user_time", "user_id", "create_time"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    conversation_id: Mapped[int] = mapped_column(index=True)
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_id: Mapped[int] = mapped_column(default=0)
    agent_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    mode: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="running")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    tokens_in: Mapped[int] = mapped_column(default=0)
    tokens_out: Mapped[int] = mapped_column(default=0)
    llm_calls: Mapped[int] = mapped_column(default=0)
    tool_calls: Mapped[int] = mapped_column(default=0)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    events_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, default=func.now())
    end_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
