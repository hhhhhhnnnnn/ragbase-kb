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
