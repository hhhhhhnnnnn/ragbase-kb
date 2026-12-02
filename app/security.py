"""M9 安全层：bcrypt 密码、JWT 签发/校验、get_current_user 全局鉴权依赖。

语义（设计 docs/specs/2026-12-01-m9-multiuser-design.md）：
- api_token 非空 = admin 主密钥（脚本旁路，映射合成 admin 身份）；空则仅 JWT 可通行
- JWT claims {sub:user_id, is_admin, ver:token_version, exp}；停用/重置密码 → ver+1 → 旧 token 即时失效
- 失败一律 401 + WWW-Authenticate: Bearer；/api/* 之外不拦（/health、静态页、/docs 豁免）
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass

import bcrypt
import jwt as pyjwt
from fastapi import Depends, HTTPException, Request
from loguru import logger
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import get_session

_RANDOM_SECRET: str | None = None


@dataclass
class Principal:
    """请求身份：api_token 主密钥映射合成 admin（id=0），JWT 映射真实 User。"""

    id: int
    username: str
    is_admin: bool


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("ascii"))
    except ValueError:
        return False


def _jwt_secret() -> str:
    global _RANDOM_SECRET
    configured = get_settings().jwt_secret
    if configured:
        return configured
    if _RANDOM_SECRET is None:
        _RANDOM_SECRET = secrets.token_urlsafe(32)
        logger.warning("jwt_secret 未配置：本次进程使用随机密钥，重启后全部会话失效；生产必设 RAGBASE_JWT_SECRET")
    return _RANDOM_SECRET


def create_access_token(user_id: int, is_admin: bool, token_version: int) -> str:
    settings = get_settings()
    now = int(__import__("time").time())
    claims = {
        "sub": str(user_id),
        "is_admin": is_admin,
        "ver": token_version,
        "exp": now + settings.session_expire_days * 86400,
    }
    return pyjwt.encode(claims, _jwt_secret(), algorithm="HS256")


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def get_current_user(request: Request, session: Session = Depends(get_session)) -> Principal:
    """全局鉴权依赖（仅拦 /api/*）。api_token 主密钥优先；其余走 JWT。"""
    from app.db.models import User

    if not request.url.path.startswith("/api/"):
        return Principal(id=0, username="anon", is_admin=True)  # /health 等豁免路径
    if request.url.path == "/api/v1/auth/login":
        return Principal(id=0, username="anon", is_admin=True)  # 登录端点自身豁免
    expected = get_settings().api_token
    provided = request.headers.get("Authorization", "")
    if expected and provided == f"Bearer {expected}":
        return Principal(id=0, username="api-token", is_admin=True)
    if not provided.startswith("Bearer "):
        raise _unauthorized("未登录")
    token = provided.removeprefix("Bearer ")
    try:
        claims = pyjwt.decode(token, _jwt_secret(), algorithms=["HS256"])
    except pyjwt.PyJWTError:
        raise _unauthorized("会话无效或已过期")
    user = session.get(User, int(claims.get("sub", 0)))
    if user is None or user.disabled or user.token_version != claims.get("ver"):
        raise _unauthorized("会话已失效")
    return Principal(id=user.id, username=user.username, is_admin=user.is_admin)
