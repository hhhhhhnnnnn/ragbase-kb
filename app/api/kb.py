"""知识库 CRUD 路由：service 异常映射为 409/404。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_embedder, get_store_factory
from app.api.files import _detail
from app.api.schemas import KbCreate, KbOut, KbUpdate
from app.db.base import get_session
from app.rag.embedder import EmbeddingError
from app.services import kb_service as kbs
from app.services.errors import KbExistsError, KbNotFoundError
from app.services import ingest_service as ing

kb_router = APIRouter(prefix="/api/v1/kb", tags=["kb"])


@kb_router.post("", response_model=KbOut)
def create_kb(body: KbCreate, session: Session = Depends(get_session)) -> KbOut:
    try:
        kb = kbs.create_kb(
            session,
            name=body.name,
            description=body.description,
            embed_model=body.embed_model,
        )
    except KbExistsError as exc:
        raise HTTPException(status_code=409, detail=f"知识库已存在: {body.name}") from exc
    return KbOut.model_validate(kb)


@kb_router.get("", response_model=list[KbOut])
def list_kbs(session: Session = Depends(get_session)) -> list[KbOut]:
    return [KbOut.model_validate(kb) for kb in kbs.list_kbs(session)]


@kb_router.get("/{name}", response_model=KbOut)
def get_kb(name: str, session: Session = Depends(get_session)) -> KbOut:
    kb = kbs.get_kb(session, name)
    if kb is None:
        raise HTTPException(status_code=404, detail=f"知识库不存在: {name}")
    return KbOut.model_validate(kb)


@kb_router.put("/{name}", response_model=KbOut)
def update_kb(name: str, body: KbUpdate, session: Session = Depends(get_session)) -> KbOut:
    kb = kbs.update_kb(session, name, description=body.description)
    if kb is None:
        raise HTTPException(status_code=404, detail=f"知识库不存在: {name}")
    return KbOut.model_validate(kb)


@kb_router.delete("/{name}")
def delete_kb(name: str, session: Session = Depends(get_session)) -> dict:
    if not kbs.delete_kb(session, name):
        raise HTTPException(status_code=404, detail=f"知识库不存在: {name}")
    return {"ok": True}


@kb_router.post("/{name}/rebuild")
def rebuild_kb(
    name: str,
    session: Session = Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
) -> dict:
    try:
        n = ing.rebuild_kb(session, name, embedder=embedder, store_factory=store_factory)
    except KbNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (EmbeddingError, ing.IngestError) as exc:
        raise HTTPException(status_code=502, detail=_detail(exc)) from exc
    return {"ok": True, "reingested": n}