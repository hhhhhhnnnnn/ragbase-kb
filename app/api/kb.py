"""知识库 CRUD 路由：M9b 归属裁决（resolve_kb）+ 用户过滤。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_embedder, get_store_factory
from app.api.files import _detail
from app.api.schemas import KbCreate, KbOut, KbUpdate
from app.db.base import get_session
from app.rag.embedder import EmbeddingError
from app.security import Principal, get_current_user
from app.services import kb_service as kbs
from app.services import scope
from app.services import ingest_service as ing
from app.services.errors import KbExistsError

kb_router = APIRouter(prefix="/api/v1/kb", tags=["kb"])


@kb_router.post("", response_model=KbOut)
def create_kb(
    body: KbCreate,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> KbOut:
    try:
        kb = kbs.create_kb(
            session, name=body.name, description=body.description,
            embed_model=body.embed_model, user_id=user.id,
        )
    except KbExistsError as exc:
        raise HTTPException(status_code=409, detail=f"知识库已存在: {body.name}") from exc
    return KbOut.model_validate(kb)


@kb_router.get("", response_model=list[KbOut])
def list_kbs(
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[KbOut]:
    return [KbOut.model_validate(kb) for kb in kbs.list_kbs(session, user)]


@kb_router.get("/{name}", response_model=KbOut)
def get_kb(
    name: str,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> KbOut:
    return KbOut.model_validate(scope.resolve_kb(session, name, user))


@kb_router.put("/{name}", response_model=KbOut)
def update_kb(
    name: str,
    body: KbUpdate,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> KbOut:
    kb = scope.resolve_kb(session, name, user)
    return KbOut.model_validate(kbs.update_kb_obj(session, kb, description=body.description))


@kb_router.delete("/{name}")
def delete_kb(
    name: str,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    kb = scope.resolve_kb(session, name, user)
    kbs.delete_kb_obj(session, kb)
    return {"ok": True}


@kb_router.post("/{name}/rebuild")
def rebuild_kb(
    name: str,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
) -> dict:
    kb = scope.resolve_kb(session, name, user)
    try:
        n = ing.rebuild_kb(session, kb, embedder=embedder, store_factory=store_factory)
    except (EmbeddingError, ing.IngestError) as exc:
        raise HTTPException(status_code=502, detail=_detail(exc)) from exc
    return {"ok": True, "reingested": n}
