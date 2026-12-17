"""文档摄取 API：上传/列表/删除/重新摄取。M9b：resolve_kb 归属裁决 + kb 对象化调用。"""
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.api import ingest_tasks
from app.api.deps import get_embedder, get_store_factory
from app.api.schemas import FileOut, ReingestIn
from app.core.config import get_settings
from app.db.base import get_session
from app.rag.embedder import EmbeddingError
from app.rag.loaders import UnsupportedFormatError
from app.rag.vectorstore import DimensionMismatch

from app.services import ingest_service as ing  # ing = ingest_service
from app.security import Principal, get_current_user
from app.services import scope

files_router = APIRouter(prefix="/api/v1/kb/{name}/files", tags=["files"])

_ERROR_MSG_MAX = 200


def _detail(exc: Exception) -> str:
    msg = getattr(exc, "error_msg", None) or str(exc)
    return msg[:_ERROR_MSG_MAX]


@files_router.post("", response_model=FileOut)
async def upload_file(
    name: str,
    file: UploadFile,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
) -> FileOut:
    data = await file.read()  # ragbase P1：异步路由，读文件不阻塞事件循环
    if len(data) > get_settings().max_file_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail="文件超过大小限制")

    kb = scope.resolve_kb(session, name, user)  # M9b：归属裁决（跨用户 404）
    try:
        f = ing.create_file_record(session, kb, file.filename, data)
    except UnsupportedFormatError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # P1 异步摄取：登记 pending 行后立即返回；嵌入/入库在后台线程池串行执行，
    # 维度不匹配等失败落 failed 行（页面引导重建索引），不在上传时 409。
    # store_factory 传入任务、在 worker 线程内构造（终审 I1：FaissVectorStore
    # 构造同步读 FAISS 索引，上传请求不得触碰向量索引/阻塞事件循环）
    ingest_tasks.spawn(f.id, kb.id, embedder, store_factory)
    return FileOut.model_validate(f)


@files_router.get("", response_model=list[FileOut])
def list_files(
    name: str,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[FileOut]:
    kb = scope.resolve_kb(session, name, user)
    return [FileOut.model_validate(f) for f in ing.list_files(session, kb)]


@files_router.delete("/{file_id:int}")
def delete_file(
    name: str,
    file_id: int,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
    store_factory=Depends(get_store_factory),  # P2 终审 C1：按后端构造 store（pgvector 下清 kb_vectors）
) -> dict:
    kb = scope.resolve_kb(session, name, user)
    # P1：摄取进行中拒绝删除（FAISS/DB 竞争防护），完成后再试
    if ingest_tasks.has_active(file_id):
        raise HTTPException(status_code=409, detail="正在索引，请稍后再试")
    if not ing.delete_file(session, kb, file_id, store_factory=store_factory):
        raise HTTPException(status_code=404, detail=f"文件不存在{file_id}")
    return {"ok": True}


@files_router.post("/{file_id:int}/reingest", response_model=FileOut)
def reingest_file(
    name: str,
    file_id: int,
    body: ReingestIn | None = None,                     # body 可选
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
) -> FileOut:
    kb = scope.resolve_kb(session, name, user)
    if ingest_tasks.has_active(file_id):  # P1：并发摄取防护
        raise HTTPException(status_code=409, detail="正在索引，请稍后再试")
    try:
        f = ing.reingest_file(session, kb, file_id, embedder=embedder,
                              store=store_factory(kb.id),
                              chunk_size=body.chunk_size if body else None,
                              chunk_overlap=body.chunk_overlap if body else None)
    except UnsupportedFormatError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except DimensionMismatch as exc:
        raise HTTPException(status_code=409, detail=f"{exc}；请对该知识库执行重建索引") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (EmbeddingError, ing.IngestError) as exc:
        raise HTTPException(status_code=502, detail=_detail(exc)) from exc
    return FileOut.model_validate(f)
