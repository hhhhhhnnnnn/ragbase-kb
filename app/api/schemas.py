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
