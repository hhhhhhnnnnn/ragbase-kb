import json

import httpx
import pytest

from app.rag.embedder import EmbeddingError, OpenAIEmbeddingClient


def _client(handler, **kw):
    return OpenAIEmbeddingClient(
        base_url="http://t/v1",
        api_key="sk-test",
        model="bge",
        batch_size=2,
        timeout=5,
        transport=httpx.MockTransport(handler),
        **kw,
    )


def test_embed_texts_batches_preserve_order():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append(body["input"])
        assert req.headers["authorization"] == "Bearer sk-test"
        assert req.url.path == "/v1/embeddings"
        assert body["model"] == "bge"
        return httpx.Response(
            200, json={"data": [{"embedding": [float(len(t)), 1.0]} for t in body["input"]]}
        )

    out = _client(handler).embed_texts(["a", "bb", "ccc"])
    assert out == [[1.0, 1.0], [2.0, 1.0], [3.0, 1.0]]
    assert seen == [["a", "bb"], ["ccc"]]  # batch_size=2 → 两批


def test_http_error_wrapped():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    with pytest.raises(EmbeddingError, match="401"):
        _client(handler).embed_texts(["x"])


def test_network_error_wrapped():
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(EmbeddingError):
        _client(handler).embed_query("x")


def test_empty_input_no_request():
    def handler(req: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("空输入不应发请求")

    assert _client(handler).embed_texts([]) == []
