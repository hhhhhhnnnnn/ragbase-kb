"""知识库 CRUD 路由：M9b 归属裁决（resolve_kb）+ 用户过滤。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api import ingest_tasks
from app.api.deps import get_embedder, get_store_factory
from app.api.files import _detail
from app.api.schemas import KbCreate, KbOut, KbSearchIn, KbUpdate
from app.core.config import get_settings
from app.db.base import get_session
from app.rag.embedder import EmbeddingError
from app.security import Principal, get_current_user
from app.services import kb_service as kbs
from app.services import scope
from app.services import ingest_service as ing
from app.services import retrieval_service as ret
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
            embed_model=body.embed_model or get_settings().default_embed_model,
            user_id=user.id,
        )
    except KbExistsError as exc:
        raise HTTPException(status_code=409, detail=f"知识库已存在: {body.name}") from exc
    except ValueError as exc:
        # 保留名/超 50 字符等 service 层防御（pydantic pattern 放行的）→ 422，绝不 500
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return KbOut.model_validate(kb)


@kb_router.get("", response_model=list[KbOut])
def list_kbs(
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[KbOut]:
    rows = kbs.list_kbs(session, user)
    counts = kbs.file_counts(session, (kb.id for kb in rows))
    out = []
    for kb in rows:
        o = KbOut.model_validate(kb)
        o.file_count = counts.get(kb.id, 0)
        out.append(o)
    return out


@kb_router.get("/{name}", response_model=KbOut)
def get_kb(
    name: str,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> KbOut:
    kb = scope.resolve_kb(session, name, user)
    o = KbOut.model_validate(kb)
    o.file_count = kbs.file_counts(session, [kb.id]).get(kb.id, 0)
    return o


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
    # P1：库内任一文件摄取进行中 → 拒绝删库
    if ingest_tasks.has_active_for_kb(kb.id):
        raise HTTPException(status_code=409, detail="正在索引，请稍后再试")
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
    if ingest_tasks.has_active_for_kb(kb.id):  # P1：rebuild 与后台摄取互斥
        raise HTTPException(status_code=409, detail="正在索引，请稍后再试")
    try:
        n = ing.rebuild_kb(session, kb, embedder=embedder, store_factory=store_factory)
    except (EmbeddingError, ing.IngestError) as exc:
        raise HTTPException(status_code=502, detail=_detail(exc)) from exc
    return {"ok": True, "reingested": n}


@kb_router.post("/{name}/search")
def search_kb(
    name: str,
    body: KbSearchIn,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
) -> dict:
    kb = scope.resolve_kb(session, name, user)
    try:
        hits = ret.search(session, kb, body.query, embedder=embedder,
                          store=store_factory(kb.id), top_k=body.top_k)
    except EmbeddingError as exc:
        raise HTTPException(status_code=502, detail=_detail(exc)) from exc
    except ValueError as exc:
        # 索引维度与当前嵌入模型不一致（换模型后未重嵌）→ 409 引导重建，绝不 500
        raise HTTPException(status_code=409, detail=f"{exc}；请对该知识库执行重建索引") from exc
    # meta 不外传：页面只需要 文件名/内容/距离（score = store 原始 L2 距离，越小越相关）
    return {"results": [
        {"chunk_id": h.chunk_id, "file_id": h.file_id,
         "filename": h.filename, "content": h.content, "score": h.score}
        for h in hits
    ]}
