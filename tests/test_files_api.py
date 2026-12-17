"""文件 API 测试。P1：上传异步化——立即返回 pending，后台线程池摄取。"""
import time

import pytest

CREATE = {"name": "samples", "description": "d", "embed_model": "e"}
TERMINAL = {"success", "failed"}


def _upload(client, name, filename, content):
    return client.post(
        f"/api/v1/kb/{name}/files",
        files={"file": (filename, content, "text/markdown")},
    )


def _wait_terminal(client, name, file_id, timeout=10.0):
    """轮询文件列表直到该文件到达终态（success/failed），返回终态行。"""
    end = time.time() + timeout
    while time.time() < end:
        rows = client.get(f"/api/v1/kb/{name}/files").json()
        row = next((r for r in rows if r["id"] == file_id), None)
        if row and row["status"] in TERMINAL:
            return row
        time.sleep(0.05)
    raise AssertionError(f"文件 {file_id} 未在 {timeout}s 内到达终态")


@pytest.fixture()
def bg_engine(settings, monkeypatch):
    """后台摄取任务使用独立会话（独立 engine，同库文件，跨线程安全）。

    生产上 ingest_tasks.session_factory 走应用引擎；测试 monkeypatch 成
    test.db 同文件引擎（check_same_thread=False，worker 线程可用）。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session as SASession

    from app.api import ingest_tasks

    engine = create_engine(
        f"sqlite:///{settings.root}/test.db",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    monkeypatch.setattr(ingest_tasks, "session_factory", lambda: SASession(engine))
    return engine


# ── 既有行为（P1 更新：等待后台终态） ──

def test_upload_ingests_and_lists(client, bg_engine):
    client.post("/api/v1/kb", json=CREATE)
    r = _upload(client, "samples", "a.md", "# 标题\n\n正文内容。".encode())
    assert r.status_code == 200
    body = r.json()
    assert "path" not in body  # FileOut 不暴露磁盘路径
    row = _wait_terminal(client, "samples", body["id"])
    assert row["status"] == "success" and row["chunk_count"] >= 1
    files = client.get("/api/v1/kb/samples/files").json()
    assert len(files) == 1 and files[0]["filename"] == "a.md"


def test_upload_unsupported_ext_415(client):
    client.post("/api/v1/kb", json=CREATE)
    assert _upload(client, "samples", "x.exe", b"MZ").status_code == 415


def test_upload_missing_kb_404(client):
    assert _upload(client, "ghost", "a.md", "内容".encode()).status_code == 404


def test_upload_filename_sanitized(client, settings, bg_engine):
    # Review Focus #1：路径穿越文件名必须消毒后落盘（M9b：目录按 kb.id）
    kb_id = client.post("/api/v1/kb", json=CREATE).json()["id"]
    r = _upload(client, "samples", "../../evil name.md", "内容".encode())
    assert r.status_code == 200
    _wait_terminal(client, "samples", r.json()["id"])
    stored = [p.name for p in (settings.uploads_dir / str(kb_id)).iterdir()]
    assert len(stored) == 1
    name = stored[0]
    assert name.startswith("1_") and ".." not in name
    assert "/" not in name and "\\" not in name
    assert name.endswith("evil_name.md")


def test_delete_file_flow(client, bg_engine):
    client.post("/api/v1/kb", json=CREATE)
    file_id = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    _wait_terminal(client, "samples", file_id)
    assert client.delete(f"/api/v1/kb/samples/files/{file_id}").json() == {"ok": True}
    assert client.delete(f"/api/v1/kb/samples/files/{file_id}").status_code == 404


def test_reingest_with_custom_chunk_size(client, bg_engine):
    client.post("/api/v1/kb", json=CREATE)
    file_id = _upload(client, "samples", "a.md", ("句子内容。" * 50).encode()).json()["id"]
    _wait_terminal(client, "samples", file_id)
    r = client.post(f"/api/v1/kb/samples/files/{file_id}/reingest",
                    json={"chunk_size": 60, "chunk_overlap": 10})
    assert r.status_code == 200 and r.json()["status"] == "success"


def test_reingest_extra_field_422(client, bg_engine):
    client.post("/api/v1/kb", json=CREATE)
    file_id = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    assert client.post(f"/api/v1/kb/samples/files/{file_id}/reingest",
                       json={"embed_model": "x"}).status_code == 422
    _wait_terminal(client, "samples", file_id)  # 后台任务收尾，避免测试结束残留


def test_rebuild_endpoint(client, bg_engine):
    client.post("/api/v1/kb", json=CREATE)
    r = _upload(client, "samples", "a.md", "内容".encode())
    _wait_terminal(client, "samples", r.json()["id"])
    resp = client.post("/api/v1/kb/samples/rebuild")
    assert resp.status_code == 200 and resp.json() == {"ok": True, "reingested": 1}
    assert client.post("/api/v1/kb/ghost/rebuild").status_code == 404


# ── P1 Task 1：异步摄取 ──

def test_upload_returns_pending_then_success(client, bg_engine):
    # Review Focus #1：上传立即返回（不等嵌入），后台摄取完成后 success
    client.post("/api/v1/kb", json=CREATE)
    r = _upload(client, "samples", "a.md", ("句子。" * 40).encode())
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pending", f"上传必须立即返回 pending，实际 {body['status']}"
    row = _wait_terminal(client, "samples", body["id"])
    assert row["status"] == "success" and row["chunk_count"] >= 1


def test_processing_status_visible(client, bg_engine):
    # 状态机 pending → processing → success：processing 必须可被列表轮询观测
    from app.api.deps import get_embedder
    from tests.fakes import FakeEmbedder

    class Slow(FakeEmbedder):
        def embed_texts(self, texts):
            time.sleep(0.3)
            return super().embed_texts(texts)

    client.app.dependency_overrides[get_embedder] = lambda: Slow()
    try:
        client.post("/api/v1/kb", json=CREATE)
        file_id = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
        seen_processing = False
        end = time.time() + 5.0
        while time.time() < end and not seen_processing:
            rows = client.get("/api/v1/kb/samples/files").json()
            seen_processing = any(r["status"] == "processing" for r in rows)
            time.sleep(0.05)
        assert seen_processing, "列表必须能观测到 processing 状态"
        row = _wait_terminal(client, "samples", file_id)
        assert row["status"] == "success"
    finally:
        client.app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()


def test_upload_failure_marks_failed(client, bg_engine):
    # Review Focus #3：嵌入失败 → 行落 failed + error_msg 用户可见（上传仍 200）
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
        assert r.status_code == 200 and r.json()["status"] == "pending"
        row = _wait_terminal(client, "samples", r.json()["id"])
        assert row["status"] == "failed" and row["error_msg"]
    finally:
        client.app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()


def test_ingest_serialized(client, bg_engine, monkeypatch):
    # 串行化：两个并发摄取不交错（锁内 a 起止后才允许 b 起）
    from app.services import ingest_service as ing

    events: list[tuple[int, str]] = []
    real = ing.ingest_file

    def traced(session, kb, file, **kwargs):
        events.append((file.id, "start"))
        time.sleep(0.1)
        try:
            return real(session, kb, file, **kwargs)
        finally:
            events.append((file.id, "end"))

    monkeypatch.setattr(ing, "ingest_file", traced)

    client.post("/api/v1/kb", json=CREATE)
    ra = _upload(client, "samples", "a.md", ("甲句子。" * 30).encode())
    rb = _upload(client, "samples", "b.md", ("乙句子。" * 30).encode())
    assert ra.status_code == 200 and rb.status_code == 200
    assert ra.json()["status"] == "pending" and rb.json()["status"] == "pending"
    a, b = ra.json()["id"], rb.json()["id"]
    _wait_terminal(client, "samples", a)
    _wait_terminal(client, "samples", b)

    assert len(events) == 4, f"两文件应各有一次起止：{events}"
    first_file = events[0][0]
    first_end = next(i for i, (fid, kind) in enumerate(events) if fid == first_file and kind == "end")
    other_start = next(i for i, (fid, kind) in enumerate(events) if fid != first_file and kind == "start")
    assert first_end < other_start, f"摄取必须串行不交错：{events}"


# ── P1 Task 2：摄取中并发操作 409 ──

@pytest.fixture()
def slow_embedder(client):
    """0.6s 慢嵌入：制造可观测的摄取活跃窗口。"""
    from app.api.deps import get_embedder
    from tests.fakes import FakeEmbedder

    class Slow(FakeEmbedder):
        def embed_texts(self, texts):
            time.sleep(0.6)
            return super().embed_texts(texts)

    client.app.dependency_overrides[get_embedder] = lambda: Slow()
    yield
    client.app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()


def _wait_active(file_id, timeout=5.0):
    """等文件进入摄取注册表（409 防护的判据状态——spawn 即活跃，早于 processing）。"""
    from app.api import ingest_tasks

    end = time.time() + timeout
    while time.time() < end:
        if ingest_tasks.has_active(file_id):
            return
        time.sleep(0.02)
    raise AssertionError(f"文件 {file_id} 未进入摄取注册表")


def test_delete_file_during_ingest_409(client, bg_engine, slow_embedder):
    # Review Focus #2：摄取进行中删除文件 → 409，完成后恢复可删
    client.post("/api/v1/kb", json=CREATE)
    fid = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    _wait_active(fid)
    r = client.delete(f"/api/v1/kb/samples/files/{fid}")
    assert r.status_code == 409 and "正在索引" in r.json()["detail"]
    row = _wait_terminal(client, "samples", fid)
    assert row["status"] == "success"
    assert client.delete(f"/api/v1/kb/samples/files/{fid}").status_code == 200


def test_reingest_during_ingest_409(client, bg_engine, slow_embedder):
    client.post("/api/v1/kb", json=CREATE)
    fid = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    _wait_active(fid)
    r = client.post(f"/api/v1/kb/samples/files/{fid}/reingest", json={})
    assert r.status_code == 409 and "正在索引" in r.json()["detail"]
    _wait_terminal(client, "samples", fid)
    assert client.post(f"/api/v1/kb/samples/files/{fid}/reingest", json={}).status_code == 200


def test_rebuild_during_ingest_409(client, bg_engine, slow_embedder):
    client.post("/api/v1/kb", json=CREATE)
    fid = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    _wait_active(fid)
    r = client.post("/api/v1/kb/samples/rebuild")
    assert r.status_code == 409 and "正在索引" in r.json()["detail"]
    _wait_terminal(client, "samples", fid)
    assert client.post("/api/v1/kb/samples/rebuild").json()["reingested"] == 1


def test_delete_kb_during_ingest_409(client, bg_engine, slow_embedder):
    client.post("/api/v1/kb", json=CREATE)
    fid = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    _wait_active(fid)
    r = client.delete("/api/v1/kb/samples")
    assert r.status_code == 409 and "正在索引" in r.json()["detail"]
    _wait_terminal(client, "samples", fid)
    assert client.delete("/api/v1/kb/samples").json() == {"ok": True}


def test_aiui_delete_kb_during_ingest_409(client, bg_engine, slow_embedder):
    # 终审 C1：/api/knowledge/{name} 删库与 /api/v1/kb/{name} 同源互斥——
    # 绕过它会在摄取中删掉 DB/上传/向量目录，后台线程继续写已删库
    client.post("/api/v1/kb", json=CREATE)
    fid = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    _wait_active(fid)
    r = client.delete("/api/knowledge/samples")
    assert r.status_code == 409 and "正在索引" in r.json()["detail"]
    _wait_terminal(client, "samples", fid)
    assert client.delete("/api/knowledge/samples").status_code == 200


def test_ingest_failure_outside_ingest_file_marks_failed(client, settings, bg_engine, monkeypatch):
    # 终审 I3：store 构造等 ingest_file 之外的异常 → 兜底落 failed，行不永挂非终态
    from app.api.deps import get_store_factory

    def broken_factory(kb_id):
        raise RuntimeError("store 构造炸了")

    client.post("/api/v1/kb", json=CREATE)
    first = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    _wait_terminal(client, "samples", first)  # 正常链路先完成，避免串行锁交错

    client.app.dependency_overrides[get_store_factory] = lambda: broken_factory
    try:
        r = _upload(client, "samples", "b.md", "内容".encode())
        assert r.status_code == 200 and r.json()["status"] == "pending", "上传不因后台会失败而阻塞"
        row = _wait_terminal(client, "samples", r.json()["id"])
        assert row["status"] == "failed" and "store 构造炸了" in (row["error_msg"] or "")
    finally:
        client.app.dependency_overrides.pop(get_store_factory, None)


def test_reingest_failure_persists_removal_to_disk(client, bg_engine, settings):
    # 终审 I2：reingest 先清旧行/向量再嵌入；嵌入失败 → 磁盘索引不得残留幽灵向量
    from app.api.deps import get_embedder
    from app.rag.embedder import EmbeddingError
    from app.rag.vectorstore import FaissVectorStore
    from tests.fakes import FakeEmbedder

    client.post("/api/v1/kb", json=CREATE)
    fid = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    _wait_terminal(client, "samples", fid)
    kb_id = client.get("/api/v1/kb/samples").json()["id"]
    before = FaissVectorStore(settings.vectorstores_dir / str(kb_id))
    assert before.index is not None and before.index.ntotal >= 1, "上传成功后磁盘应有向量"

    class Boom:
        model = "x"
        def embed_texts(self, texts):
            raise EmbeddingError("api down")

    client.app.dependency_overrides[get_embedder] = lambda: Boom()
    try:
        r = client.post(f"/api/v1/kb/samples/files/{fid}/reingest", json={})
        assert r.status_code == 502
    finally:
        client.app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()

    fresh = FaissVectorStore(settings.vectorstores_dir / str(kb_id))  # 新实例 = 读磁盘
    assert fresh.index is None or fresh.index.ntotal == 0, \
        "旧向量必须随失败持久化移除，不能成为磁盘幽灵（重启后复活占用 top_k）"


def test_registry_lock_under_concurrency():
    # 终审 I4：sync 路由线程查询与事件循环 register/pop 并发 → 无
    # "dictionary changed size during iteration"
    import threading

    from app.api import ingest_tasks

    errors: list[BaseException] = []

    def churn(n: int):
        try:
            for i in range(n):
                ingest_tasks.register(10_000 + i, 1, None)
                ingest_tasks.has_active_for_kb(1)
                ingest_tasks.has_active(10_000 + i)
                ingest_tasks.pop(10_000 + i)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=churn, args=(400,)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert ingest_tasks.has_active_for_kb(1) is False
