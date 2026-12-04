"""M9 认证端点：登录签发 JWT；/me 返回当前身份。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import get_session
from app.db.models import User
from app.security import Principal, create_access_token, get_current_user, verify_password

auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_GENERIC = "用户名或密码错误"  # 不区分"用户不存在/密码错误"，防枚举


class LoginIn(BaseModel):
    username: str
    password: str


@auth_router.post("/login")
def login(body: LoginIn, session: Session = Depends(get_session)) -> dict:
    user = session.scalar(select(User).where(User.username == body.username))
    if user is None or user.disabled or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail=_GENERIC)
    return {
        "access_token": create_access_token(user.id, user.is_admin, user.token_version),
        "token_type": "bearer",
        "username": user.username,
        "is_admin": user.is_admin,
    }


@auth_router.get("/me")
def me(user: Principal = Depends(get_current_user)) -> dict:
    return {"id": user.id, "username": user.username, "is_admin": user.is_admin}
