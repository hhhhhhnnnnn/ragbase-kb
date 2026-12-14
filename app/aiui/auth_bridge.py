"""AIUI 认证桥接核心（plan Task 1）：/api/auth/status 的自校验解析器。

同源约束（Ruling）：JWT 密钥与 M9 claims 校验语义直接复用 app.security 的
_jwt_secret（只读导入，不改既有文件，零漂移）；api_token 主密钥判定与
get_current_user 的 Bearer 匹配规则逐字一致。status 失败一律返回
{"authenticated": false}（不抛）——前端 auth.ts verifyAndStoreToken 只认
res.ok + data.authenticated，401/500 都会破坏令牌登录流程（plan Review Focus #1）。

login 不在本文件：POST /aiui/auth/login 直接委托 app.api.auth.login 路由函数
（P0/P1 网关同款手法——调用既有函数而非复制语义）。
"""
import jwt as pyjwt
from fastapi import Request
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.security import Principal, _jwt_secret

_NOT_AUTH = {"authenticated": False}


def _not_auth() -> dict:
    return dict(_NOT_AUTH)


def principal_from_bearer(session: Session, provided: str) -> Principal | None:
    """Bearer → Principal（api_token 主密钥 / M9 JWT），失败 None（不抛）。

    Task 4 D3：非 /api 契约路径（/sessions*、/run）的身份来源——get_current_user
    对非 /api 路径恒豁免为 anon admin，无法承载 JWT 身份。"""
    from app.db.models import User

    expected = get_settings().api_token
    if expected and provided == f"Bearer {expected}":
        return Principal(id=0, username="api-token", is_admin=True)
    if not provided.startswith("Bearer "):
        return None
    try:
        claims = pyjwt.decode(provided.removeprefix("Bearer "), _jwt_secret(), algorithms=["HS256"])
    except pyjwt.PyJWTError:
        return None
    try:
        user = session.get(User, int(claims.get("sub", 0)))
    except (TypeError, ValueError):
        return None
    if user is None or user.disabled or user.token_version != claims.get("ver"):
        return None
    return Principal(id=user.id, username=user.username, is_admin=user.is_admin)


def resolve_status(session: Session, request: Request) -> dict:
    """api_token 主密钥优先，其次 JWT（存在/未停用/ver 一致）——同 get_current_user 规则。"""
    p = principal_from_bearer(session, request.headers.get("Authorization", ""))
    if p is None:
        return _not_auth()
    return {"authenticated": True, "username": p.username, "is_admin": p.is_admin}
