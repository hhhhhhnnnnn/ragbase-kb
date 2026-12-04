"""M9 admin 用户管理：仅 admin（403）；停用/重置密码均 token_version+1 使旧 JWT 即时失效。

守卫：admin 不可停用/降级自己（防自锁死）。
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import get_session
from app.db.models import User
from app.security import Principal, get_current_user, hash_password

users_router = APIRouter(prefix="/api/v1/users", tags=["users"])


def _check_pw_72b(v: str | None) -> str | None:
    # bcrypt 硬上限 72 **字节**（utf-8）：超限直接 422，绝不能进 hashpw 变 500（终审 Important#3）
    if v is not None and len(v.encode("utf-8")) > 72:
        raise ValueError("密码过长（UTF-8 编码超 72 字节）")
    return v


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1)
    is_admin: bool = False

    _pw = field_validator("password")(_check_pw_72b)


class UserPatch(BaseModel):
    disabled: bool | None = None
    password: str | None = Field(default=None, min_length=1)
    is_admin: bool | None = None

    _pw = field_validator("password")(_check_pw_72b)


def _require_admin(user: Principal) -> None:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="需要 admin 权限")


def _out(u: User) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "is_admin": u.is_admin,
        "disabled": u.disabled,
        "create_time": u.create_time.isoformat() if u.create_time else None,
    }


@users_router.get("")
def list_users(
    admin: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    _require_admin(admin)
    return [_out(u) for u in session.scalars(select(User).order_by(User.id)).all()]


@users_router.post("")
def create_user(
    body: UserCreate,
    admin: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    _require_admin(admin)
    if session.scalar(select(User).where(User.username == body.username)) is not None:
        raise HTTPException(status_code=409, detail=f"用户名已存在：{body.username}")
    u = User(username=body.username, password_hash=hash_password(body.password), is_admin=body.is_admin)
    session.add(u)
    session.commit()
    return _out(u)


@users_router.patch("/{user_id:int}")
def patch_user(
    user_id: int,
    body: UserPatch,
    admin: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    _require_admin(admin)
    u = session.get(User, user_id)
    if u is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if u.id == admin.id and (body.disabled or body.is_admin is False):
        raise HTTPException(status_code=409, detail="不能停用或降级自己")
    touched = False
    if body.disabled is not None and body.disabled != u.disabled:
        u.disabled = body.disabled
        u.token_version += 1
        touched = True
    if body.password is not None:
        u.password_hash = hash_password(body.password)
        u.token_version += 1
        touched = True
    if body.is_admin is not None:
        u.is_admin = body.is_admin
        touched = True
    if touched:
        session.commit()
    return _out(u)
