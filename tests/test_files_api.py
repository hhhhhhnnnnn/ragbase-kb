CREATE = {"name": "samples", "description": "d", "embed_model": "e"}


def _upload(client, name, filename, content):
    return client.post(
        f"/api/v1/kb/{name}/files",
        files={"file": (filename, content, "text/markdown")},
    )


def test_upload_ingests_and_lists(client):
    client.post("/api/v1/kb", json=CREATE)
    r = _upload(client, "samples", "a.md", "# 标题\n\n正文内容。".encode())
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "success" and body["chunk_count"] >= 1
    assert "path" not in body  # FileOut 不暴露磁盘路径
    files = client.get("/api/v1/kb/samples/files").json()
    assert len(files) == 1 and files[0]["filename"] == "a.md"


def test_upload_unsupported_ext_415(client):
    client.post("/api/v1/kb", json=CREATE)
    assert _upload(client, "samples", "x.exe", b"MZ").status_code == 415


def test_upload_missing_kb_404(client):
    assert _upload(client, "ghost", "a.md", "内容".encode()).status_code == 404


def test_upload_filename_sanitized(client, settings):
    # Review Focus #1：路径穿越文件名必须消毒后落盘（M9b：目录按 kb.id）
    kb_id = client.post("/api/v1/kb", json=CREATE).json()["id"]
    r = _upload(client, "samples", "../../evil name.md", "内容".encode())
    assert r.status_code == 200
    stored = [p.name for p in (settings.uploads_dir / str(kb_id)).iterdir()]
    assert len(stored) == 1
    name = stored[0]
    assert name.startswith("1_") and ".." not in name
    assert "/" not in name and "\\" not in name
    assert name.endswith("evil_name.md")


def test_delete_file_flow(client):
    client.post("/api/v1/kb", json=CREATE)
    file_id = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    assert client.delete(f"/api/v1/kb/samples/files/{file_id}").json() == {"ok": True}
    assert client.delete(f"/api/v1/kb/samples/files/{file_id}").status_code == 404


def test_reingest_with_custom_chunk_size(client):
    client.post("/api/v1/kb", json=CREATE)
    file_id = _upload(client, "samples", "a.md", ("句子内容。" * 50).encode()).json()["id"]
    r = client.post(f"/api/v1/kb/samples/files/{file_id}/reingest",
                    json={"chunk_size": 60, "chunk_overlap": 10})
    assert r.status_code == 200 and r.json()["status"] == "success"


def test_reingest_extra_field_422(client):
    client.post("/api/v1/kb", json=CREATE)
    file_id = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    assert client.post(f"/api/v1/kb/samples/files/{file_id}/reingest",
                       json={"embed_model": "x"}).status_code == 422


def test_rebuild_endpoint(client):
    client.post("/api/v1/kb", json=CREATE)
    _upload(client, "samples", "a.md", "内容".encode())
    r = client.post("/api/v1/kb/samples/rebuild")
    assert r.status_code == 200 and r.json() == {"ok": True, "reingested": 1}
    assert client.post("/api/v1/kb/ghost/rebuild").status_code == 404


def test_upload_embedder_failure_502(client):
    # Review Focus #2：上游 embedding 失败 → 502 + 文件落库 failed + error_msg 可见
    from app.api.deps import get_embedder
    from app.rag.embedder import EmbeddingError
    from tests.fakes import FakeEmbedder

    class Boom:
        model = "x"

        def embed_texts(self, texts):
            raise EmbeddingError("api down")

    client.app.dependency_overrides[get_embedder] = lambda: Boom()
    try:
        client.post("/api/v1/kb", json=CREATE)
        r = _upload(client, "samples", "a.md", "内容".encode())
        assert r.status_code == 502
        files = client.get("/api/v1/kb/samples/files").json()
        assert files[0]["status"] == "failed" and files[0]["error_msg"]
    finally:
        client.app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
