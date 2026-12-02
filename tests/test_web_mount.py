"""M6 Task 5：web/dist 挂载与 SPA fallback（RF#5：dist 缺失时不挂载）。"""
from fastapi.testclient import TestClient
from starlette.routing import Mount

from app import main


def test_no_mount_when_dist_missing(tmp_path, monkeypatch):
    # RF#5：纯 API 部署（无前端构建产物）→ 不挂载，行为与 M5 完全一致
    monkeypatch.setattr(main, "_WEB_DIST", tmp_path / "nope")
    app = main.create_app()
    assert all(not (isinstance(r, Mount) and r.path == "/") for r in app.routes)


def test_mount_serves_index_and_spa_fallback(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>ragbase console</html>", encoding="utf-8")
    monkeypatch.setattr(main, "_WEB_DIST", dist)
    with TestClient(main.create_app()) as client:
        r1 = client.get("/")
        assert r1.status_code == 200 and "ragbase console" in r1.text
        # SPA 前端路由刷新：非 api 路径回落 index.html
        r2 = client.get("/chat/1")
        assert r2.status_code == 200 and "ragbase console" in r2.text
        # api 路径不受 fallback 劫持：未知 api 仍是 404 JSON
        r4 = client.get("/api/v1/nope")
        assert r4.status_code == 404
        # 既有 API 照常
        r3 = client.get("/health")
        assert r3.status_code == 200 and r3.json()["status"] == "ok"
