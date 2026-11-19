"""KB API 请求/响应 schema。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class KbCreate(BaseModel):
    name: str = Field(pattern=r"^[\w-]+$", min_length=1, max_length=100)
    description: str = ""
    embed_model: str = Field(min_length=1)


class KbUpdate(BaseModel):
    # extra="forbid"：请求体出现 embed_model 等额外字段即 422（建库绑定模型，禁止更新）
    model_config = ConfigDict(extra="forbid")

    description: str


class KbOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    embed_model: str
    create_time: datetime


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
    # 默认即智能（设计 §10-1）：不传 mode 直接获得工具能力；非法值由 Literal → 422
    mode: Literal["rag", "agent", "agent_with_kb"] = "agent_with_kb"
    top_k: int | None = None                  # 可选覆盖 settings.chat_top_k
    score_threshold: float | None = None      # 可选覆盖；注意别用 or 判断（0.0 合法）