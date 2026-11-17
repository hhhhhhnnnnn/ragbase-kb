"""KB API 请求/响应 schema。"""
from __future__ import annotations

from datetime import datetime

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
