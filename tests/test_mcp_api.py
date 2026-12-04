"""M5 Task 1 测试：MCP 连接配置 CRUD。"""


def _create(client, **overrides):
    body = {"server_name": "demo", "transport": "stdio",
            "command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "D:/tmp"],
            "env": {"A": "1", "B": "2"}, "timeout": 45, "description": "测试"}
    body.update(overrides)
    return client.post("/api/v1/mcp", json=body)


def test_crud_full_lifecycle(client):
    r = _create(client)
    assert r.status_code == 200
    out = r.json()
    assert out["id"] > 0 and out["server_name"] == "demo"
    assert out["transport"] == "stdio" and out["command"] == "npx"
    assert out["args_json"] == ["-y", "@modelcontextprotocol/server-filesystem", "D:/tmp"]
    assert out["env_json"] == {"A": "1", "B": "2"}   # env 原样往返（Task 2 透传的地基）
    assert out["timeout"] == 45 and out["enabled"] is True and out["cwd"] is None

    assert [c["server_name"] for c in client.get("/api/v1/mcp").json()] == ["demo"]
    assert client.get(f"/api/v1/mcp/{out['id']}").json()["server_name"] == "demo"

    # PUT 只动传入字段
    r = client.put(f"/api/v1/mcp/{out['id']}", json={"enabled": False, "timeout": 60})
    assert r.status_code == 200
    got = r.json()
    assert got["enabled"] is False and got["timeout"] == 60
    assert got["command"] == "npx" and got["args_json"][0] == "-y"   # 未传字段原值

    assert client.delete(f"/api/v1/mcp/{out['id']}").json() == {"ok": True}
    assert client.get(f"/api/v1/mcp/{out['id']}").status_code == 404


def test_duplicate_name_409(client):
    _create(client)
    assert _create(client).status_code == 409


def test_stdio_without_command_422(client):
    assert _create(client, transport="stdio", command=None).status_code == 422


def test_sse_without_url_422(client):
    assert _create(client, transport="sse", url=None).status_code == 422


def test_streamable_http_without_url_422(client):
    r = client.post("/api/v1/mcp",
                    json={"server_name": "h", "transport": "streamable_http",
                          "command": "npx"})   # command 是干扰项：http 传输看的是 url
    assert r.status_code == 422


def test_update_forbids_identity_fields(client):
    sid = _create(client).json()["id"]
    assert client.put(f"/api/v1/mcp/{sid}", json={"server_name": "hacked"}).status_code == 422
    assert client.put(f"/api/v1/mcp/{sid}", json={"transport": "sse"}).status_code == 422


def test_invalid_transport_422(client):
    r = client.post("/api/v1/mcp",
                    json={"server_name": "x", "transport": "bogus", "url": "http://a"})
    assert r.status_code == 422


def test_timeout_default_30(client):
    r = client.post("/api/v1/mcp",
                    json={"server_name": "d2", "transport": "sse", "url": "http://a/sse"})
    assert r.json()["timeout"] == 30


def test_missing_404(client):
    assert client.get("/api/v1/mcp/99999").status_code == 404
    assert client.put("/api/v1/mcp/99999", json={"enabled": True}).status_code == 404
    assert client.delete("/api/v1/mcp/99999").status_code == 404
