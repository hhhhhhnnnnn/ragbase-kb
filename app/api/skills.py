"""技能 CRUD 路由（P3 计划 Task 6，design §5.2）：own 隔离——user_id 无 FK 的
归属列（0 = 系统托管池），任何读写都以 `user_id == principal.id` 过滤；
他人技能一律 404（不暴露存在性）。重名（同 user_id）→ 409。
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas import SkillCreate, SkillEnabledIn, SkillOut, SkillUpdate
from app.db.base import get_session
from app.db.models import Skill
from app.security import Principal, get_current_user

skills_router = APIRouter(prefix="/api/v1/skills", tags=["skills"])


def _own(session: Session, sid: int, user: Principal) -> Skill:
    row = session.get(Skill, sid)
    if row is None or row.user_id != user.id:
        raise HTTPException(status_code=404, detail=f"技能不存在: {sid}")
    return row


@skills_router.get("")
def list_skills(
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[SkillOut]:
    rows = session.scalars(
        select(Skill).where(Skill.user_id == user.id).order_by(Skill.update_time.desc())
    ).all()
    return [SkillOut.model_validate(r) for r in rows]


@skills_router.post("", response_model=SkillOut)
def create_skill(
    body: SkillCreate,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> SkillOut:
    row = Skill(user_id=user.id, name=body.name,
                description=body.description, content=body.content,
                enabled=body.enabled)
    session.add(row)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail=f"技能已存在: {body.name}") from exc
    session.refresh(row)
    return SkillOut.model_validate(row)


@skills_router.get("/{sid:int}", response_model=SkillOut)
def get_skill(
    sid: int,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> SkillOut:
    return SkillOut.model_validate(_own(session, sid, user))


@skills_router.put("/{sid:int}", response_model=SkillOut)
def update_skill(
    sid: int,
    body: SkillUpdate,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> SkillOut:
    row = _own(session, sid, user)
    updates = body.model_dump(exclude_unset=True)
    # 终审 I2：显式 null 不得写非空列（曾落 IntegrityError 被误报 409）
    if any(v is None for v in updates.values()):
        raise HTTPException(status_code=422, detail="字段不可为 null；省略字段即不修改")
    for field, value in updates.items():
        setattr(row, field, value)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail=f"技能已存在: {body.name}") from exc
    session.refresh(row)
    return SkillOut.model_validate(row)


@skills_router.patch("/{sid:int}/enabled", response_model=SkillOut)
def set_enabled(
    sid: int,
    body: SkillEnabledIn,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> SkillOut:
    row = _own(session, sid, user)
    row.enabled = body.enabled
    session.commit()
    session.refresh(row)
    return SkillOut.model_validate(row)


@skills_router.delete("/{sid:int}")
def delete_skill(
    sid: int,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    row = _own(session, sid, user)
    session.delete(row)
    session.commit()
    return {"ok": True}
