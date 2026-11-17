"""文档摄取 API：上传/列表/删除/重新摄取。异常映射见各路由内 try/except。"""
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_embedder, get_store_factory
from app.api.schemas import FileOut, ReingestIn
from app.core.config import get_settings
from app.db.base import get_session
from app.rag.embedder import EmbeddingError
from app.rag.loaders import UnsupportedFormatError

from app.services import kb_service as kbs      # kbs = kb_service
from app.services import ingest_service as ing  # ing = ingest_service
from app.services.errors import KbNotFoundError

files_router = APIRouter(prefix="/api/v1/kb/{name}/files", tags=["files"])

_ERROR_MSG_MAX = 200


def _detail(exc: Exception) -> str:
    msg = getattr(exc, "error_msg", None) or str(exc)
    return msg[:_ERROR_MSG_MAX]


@files_router.post("", response_model=FileOut)
def upload_file(
    name: str,
    file: UploadFile,
    session: Session = Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
) -> FileOut:
    data = file.file.read()
    if len(data) > get_settings().max_file_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail="文件超过大小限制")

    try:
        f = ing.create_file_record(session, name, file.filename, data)
        kb = kbs.get_kb(session, name)
        f = ing.ingest_file(session, kb, f, embedder=embedder, store=store_factory(name))
    except KbNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UnsupportedFormatError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (EmbeddingError, ing.IngestError) as exc:
        raise HTTPException(status_code=502, detail=_detail(exc)) from exc

    return FileOut.model_validate(f)


@files_router.get("", response_model=list[FileOut])
def list_files(name: str, session: Session = Depends(get_session)) -> list[FileOut]:
    if kbs.get_kb(session, name) is None:
        raise HTTPException(status_code=404, detail=f"知识库不存在：{name}")
    return [FileOut.model_validate(f) for f in ing.list_files(session, name)]


@files_router.delete("/{file_id:int}")
def delete_file(name: str, file_id: int, session: Session = Depends(get_session)) -> dict:
    if not ing.delete_file(session, name, file_id):
        raise HTTPException(status_code=404, detail=f"文件不存在{file_id}")
    return {"ok": True}


@files_router.post("/{file_id:int}/reingest", response_model=FileOut)
def reingest_file(
    name: str,
    file_id: int,
    body: ReingestIn | None = None,                     # body 可选
    session: Session = Depends(get_session),
    embedder=Depends(get_embedder),
    store_factory=Depends(get_store_factory),
) -> FileOut:
    try:
        f = ing.reingest_file(session, name, file_id, embedder=embedder,
                              store=store_factory(name),
                              chunk_size=body.chunk_size if body else None,
                              chunk_overlap=body.chunk_overlap if body else None)
    except KbNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UnsupportedFormatError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (EmbeddingError, ing.IngestError) as exc:
        raise HTTPException(status_code=502, detail=_detail(exc)) from exc
    return FileOut.model_validate(f)
