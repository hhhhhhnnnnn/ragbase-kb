CREATE_BODY = {"name": "samples", "description": "d",
               "embed_model": "bge-large-zh-v1.5"}


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_kb_crud_flow(client):
    assert client.post("/api/v1/kb", json=CREATE_BODY).status_code == 200
    r = client.get("/api/v1/kb/samples")
    assert r.status_code == 200 and r.json()["embed_model"] == "bge-large-zh-v1.5"
    assert client.get("/api/v1/kb").json()[0]["name"] == "samples"
    assert client.put("/api/v1/kb/samples",
                      json={"description": "n"}).json()["description"] == "n"
    assert client.delete("/api/v1/kb/samples").json() == {"ok": True}
    assert client.get("/api/v1/kb/samples").status_code == 404


def test_create_duplicate_kb_returns_409(client):
    client.post("/api/v1/kb", json=CREATE_BODY)
    assert client.post("/api/v1/kb", json=CREATE_BODY).status_code == 409


def test_create_kb_path_unsafe_name_422(client):
    assert client.post(
        "/api/v1/kb", json={**CREATE_BODY, "name": "a/b"}).status_code == 422


def test_get_missing_kb_returns_404(client):
    assert client.get("/api/v1/kb/ghost").status_code == 404


def test_update_embed_model_rejected(client):
    client.post("/api/v1/kb", json=CREATE_BODY)
    r = client.put("/api/v1/kb/samples",
                   json={"description": "x", "embed_model": "other"})
    assert r.status_code == 422


# ── embed_model 可选化（frontend-kb-users-pages Task 2）──
def test_create_kb_without_embed_model_uses_default(client):
    r = client.post("/api/v1/kb", json={"name": "auto", "description": "d"})
    assert r.status_code == 200 and r.json()["embed_model"] == "bge-large-zh-v1.5"


# ── KbOut.file_count（frontend-kb-users-pages Task 3）──
def test_kb_file_count_in_list_and_get(client):
    client.post("/api/v1/kb", json=CREATE_BODY)
    assert client.get("/api/v1/kb").json()[0]["file_count"] == 0
    fid = client.post("/api/v1/kb/samples/files",
                      files={"file": ("a.md", "内容".encode(), "text/markdown")}).json()["id"]
    assert client.get("/api/v1/kb/samples").json()["file_count"] == 1
    assert client.get("/api/v1/kb").json()[0]["file_count"] == 1
    client.delete(f"/api/v1/kb/samples/files/{fid}")
    assert client.get("/api/v1/kb").json()[0]["file_count"] == 0


# ── 库名 422 + 删库 uploads 物理清理（frontend-kb-users-pages Task 5）──
def test_create_kb_reserved_and_overlong_name_422(client):
    # service 层 ValueError（保留名/超 50 字符）必须映射 422，绝不 500
    assert client.post("/api/v1/kb", json={**CREATE_BODY, "name": "con"}).status_code == 422
    assert client.post("/api/v1/kb", json={**CREATE_BODY, "name": "a" * 51}).status_code == 422


def test_delete_kb_removes_uploads_dir(client, settings):
    kb_id = client.post("/api/v1/kb", json=CREATE_BODY).json()["id"]
    client.post("/api/v1/kb/samples/files",
                files={"file": ("a.md", "内容".encode(), "text/markdown")})
    assert (settings.uploads_dir / str(kb_id)).exists()
    client.delete("/api/v1/kb/samples")
    assert not (settings.uploads_dir / str(kb_id)).exists()


# ── search 端点（frontend-kb-users-pages Task 1）──
def _search(client, name, body):
    return client.post(f"/api/v1/kb/{name}/search", json=body)


def _first_chunk_content(session):
    from sqlalchemy import select

    from app.db.models import KBChunk
    return session.execute(select(KBChunk)).scalars().first().content


def test_search_returns_hits_with_filename(client, session):
    client.post("/api/v1/kb", json=CREATE_BODY)
    client.post("/api/v1/kb/samples/files",
                files={"file": ("a.md", "部署手册正文内容，用于检索验证。".encode(), "text/markdown")})
    # FakeEmbedder 是长度向量：query 取 chunk 实际内容保证等长命中（同 test_retrieval_service 模式）
    r = _search(client, "samples", {"query": _first_chunk_content(session)})
    assert r.status_code == 200
    hits = r.json()["results"]
    assert hits and hits[0]["filename"] == "a.md" and isinstance(hits[0]["score"], (int, float))
    assert "meta" not in hits[0] and "path" not in hits[0]


def test_search_empty_kb_returns_empty_list(client):
    client.post("/api/v1/kb", json={"name": "empty", "description": "", "embed_model": "e"})
    assert _search(client, "empty", {"query": "任意"}).json() == {"results": []}


def test_search_ghost_kb_404_and_blank_query_422(client):
    assert _search(client, "ghost", {"query": "x"}).status_code == 404
    client.post("/api/v1/kb", json={"name": "samples", "description": "", "embed_model": "e"})
    assert _search(client, "samples", {"query": ""}).status_code == 422
    assert _search(client, "samples", {"query": "x", "extra": 1}).status_code == 422


def test_search_embedder_failure_502(client):
    from app.api.deps import get_embedder
    from app.rag.embedder import EmbeddingError

    class Boom:
        model = "x"

        def embed_query(self, text):
            raise EmbeddingError("api down")

    client.post("/api/v1/kb", json=CREATE_BODY)
    client.app.dependency_overrides[get_embedder] = lambda: Boom()
    try:
        assert _search(client, "samples", {"query": "部署"}).status_code == 502
    finally:
        from tests.fakes import FakeEmbedder
        client.app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
