"""P4 自定义智能体 CRUD（design 2026-12-17）：own + admin 共享池。

归属照 skills.py（user_id 无 FK 项目统一模式），两点扩展：
- 列表/读 = own + 共享池（共享 agent 全员可见可用）；写 = own 或（共享池行且 admin）；
- admin 创建恒落共享池（user_id=0，照 kb/attachments 的 `0 if is_admin` 惯例）。

保留字 = manifests.AGENTS 静态智能体名（自定义 agent 不得劫持通用对话选择器，
spec 裁定「名称解析优先级 own > 共享池 > 静态」的前提）。
引用字段（kb_id/skill_ids/mcp_ids）不做事存在校验——悬空引用由运行时自愈兜底
（load_skill miss 引导文本 / open_bundle 跳过），spec「引用分发语义」。
PUT 显式 null：kb_id（解绑）/ mcp_ids（全部连接）合法，其余 → 422（账本 Ruling）。
"""
import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.aiui.manifests import AGENTS
from app.api.schemas import AgentCreate, AgentOut, AgentUpdate
from app.db.base import get_session
from app.db.models import AgentDefinition, KB, MCPConnection, Skill
from app.security import Principal, get_current_user

agents_router = APIRouter(prefix="/api/v1/agents", tags=["agents"])

_NAME_RE = re.compile(r"^[\w-]{1,64}$")
RESERVED_NAMES = frozenset(a["name"] for a in AGENTS)
_NULLABLE_FIELDS = frozenset({"kb_id", "mcp_ids"})  # 显式 null 合法（解绑/全部连接）


def _validate_name(name: str) -> None:
    if not _NAME_RE.match(name):
        raise HTTPException(status_code=422, detail="名称仅限中英文/数字/下划线/连字符，1-64 字符，禁空格")
    if name in RESERVED_NAMES:
        raise HTTPException(status_code=422, detail=f"名称为保留的通用智能体名: {name}")


def _validate_kb(session: Session, kb_id: int | None, user: Principal) -> None:
    """普通用户仅可绑自己的库（resolve_kb 同语义：托管池/他人库不可）；admin 任意。"""
    if kb_id is None:
        return
    kb = session.get(KB, kb_id)
    if kb is None or (not user.is_admin and kb.user_id != user.id):
        raise HTTPException(status_code=422, detail=f"知识库不可绑定: {kb_id}")


def _validate_skills(session: Session, ids: list[int] | None, user: Principal) -> None:
    """P4 终审 Important 6：skill_ids 候选 = 调用者自己的技能（技能页同源可见集合）。
    他人技能 id 一律 422——否则 AgentOut 回显他人技能名 = 私有元数据枚举。"""
    if not ids:
        return
    owned = set(session.scalars(
        select(Skill.id).where(Skill.user_id == user.id, Skill.id.in_(ids))))
    if len(owned) != len(set(ids)):
        raise HTTPException(status_code=422, detail="skill_ids 含不可选用的技能（不存在或不属于你）")


def _readable(session: Session, aid: int, user: Principal) -> AgentDefinition:
    """读可见性：own + 共享池；他人私有 404 不暴露存在性。"""
    row = session.get(AgentDefinition, aid)
    if row is None or (row.user_id != user.id and row.user_id != 0):
        raise HTTPException(status_code=404, detail=f"智能体不存在: {aid}")
    return row


def _writable(session: Session, aid: int, user: Principal) -> AgentDefinition:
    """写权限：own 或（共享池行且 admin）；其余 404。"""
    row = session.get(AgentDefinition, aid)
    if row is None or (row.user_id != user.id and not (row.user_id == 0 and user.is_admin)):
        raise HTTPException(status_code=404, detail=f"智能体不存在: {aid}")
    return row


def _out(session: Session, row: AgentDefinition) -> AgentOut:
    """AgentOut + 渲染辅助字段（join 计算，悬空引用丢弃；name 顺序按引用列表）。"""
    out = AgentOut.model_validate(row)
    kb = session.get(KB, row.kb_id) if row.kb_id is not None else None
    out.kb_name = kb.name if kb is not None else None
    out.skill_names = [s.name for s in (session.get(Skill, i) for i in (row.skill_ids or []))
                       if s is not None]
    out.mcp_names = [c.server_name for c in (session.get(MCPConnection, i) for i in (row.mcp_ids or []))
                     if c is not None]
    return out


@agents_router.get("", response_model=list[AgentOut])
def list_agents(
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[AgentOut]:
    rows = session.scalars(
        select(AgentDefinition)
        .where(AgentDefinition.user_id.in_([user.id, 0]))
        .order_by(AgentDefinition.update_time.desc())
    ).all()
    return [_out(session, r) for r in rows]


@agents_router.post("", response_model=AgentOut)
def create_agent(
    body: AgentCreate,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> AgentOut:
    _validate_name(body.name)
    _validate_kb(session, body.kb_id, user)
    _validate_skills(session, body.skill_ids, user)
    row = AgentDefinition(
        user_id=0 if user.is_admin else user.id,
        name=body.name,
        description=body.description,
        system_prompt=body.system_prompt,
        mode=body.mode,
        kb_id=body.kb_id,
        skill_ids=body.skill_ids,
        mcp_ids=body.mcp_ids,
        enabled=body.enabled,
    )
    session.add(row)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail=f"智能体已存在: {body.name}") from exc
    session.refresh(row)
    return _out(session, row)


@agents_router.get("/by-name/{name}", response_model=AgentOut)
def agent_by_name(
    name: str,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> AgentOut:
    """聊天页深链身份取数。解析优先级 own > 共享池（同名两行时 own 胜）；
    **仅 enabled**——停用 agent 不可经深链新开对话（终审 Important 2）。"""
    rows = session.scalars(
        select(AgentDefinition).where(
            AgentDefinition.name == name,
            AgentDefinition.enabled.is_(True),
            AgentDefinition.user_id.in_([user.id, 0]),
        )
    ).all()
    own = next((r for r in rows if r.user_id == user.id), None)
    row = own or next((r for r in rows if r.user_id == 0), None)
    if row is None:
        raise HTTPException(status_code=404, detail=f"智能体不存在: {name}")
    return _out(session, row)


@agents_router.get("/{aid:int}", response_model=AgentOut)
def get_agent(
    aid: int,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> AgentOut:
    return _out(session, _readable(session, aid, user))


@agents_router.put("/{aid:int}", response_model=AgentOut)
def update_agent(
    aid: int,
    body: AgentUpdate,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> AgentOut:
    row = _writable(session, aid, user)
    updates = body.model_dump(exclude_unset=True)
    # P3 I2 同款守卫：显式 null 不得写非空列——kb_id/mcp_ids 例外（合法 null 语义）
    if any(v is None for f, v in updates.items() if f not in _NULLABLE_FIELDS):
        raise HTTPException(status_code=422, detail="字段不可为 null；省略字段即不修改")
    if "name" in updates:
        _validate_name(updates["name"])
    if "kb_id" in updates:
        _validate_kb(session, updates["kb_id"], user)
    if updates.get("skill_ids"):
        _validate_skills(session, updates["skill_ids"], user)
    for field, value in updates.items():
        setattr(row, field, value)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail=f"智能体已存在: {body.name}") from exc
    session.refresh(row)
    return _out(session, row)


@agents_router.delete("/{aid:int}")
def delete_agent(
    aid: int,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    row = _writable(session, aid, user)
    session.delete(row)
    session.commit()
    return {"ok": True}
