import json

import httpx

from app.agent.tools.web_search import search_web
from app.core.config import get_settings

_TAVILY_BODY = {
    "results": [
        {"title": "标题一", "url": "https://a.com/1", "content": "摘要一"},
        {"title": "标题二", "url": "https://a.com/2", "content": "摘要二"},
    ]
}


def test_tavily_success_format(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    monkeypatch.setenv("RAGBASE_SEARCH_API_KEY", "sk-search")
    get_settings.cache_clear()
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append(body)
        assert body["api_key"] == "sk-search" and body["query"] == "今天天气"
        assert body["max_results"] == 5
        return httpx.Response(200, json=_TAVILY_BODY)

    try:
        out = search_web("今天天气", transport=httpx.MockTransport(handler))
        assert "[1] 标题一" in out and "摘要一" in out and "(https://a.com/1)" in out
        assert "[2] 标题二" in out and "(https://a.com/2)" in out
        assert seen == [{"api_key": "sk-search", "query": "今天天气", "max_results": 5}]
    finally:
        get_settings.cache_clear()  # 不把带 tmp_path/key 的缓存实例漏给其他测试


def test_http_error_returns_failure_text(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    monkeypatch.setenv("RAGBASE_SEARCH_API_KEY", "sk-bad")
    get_settings.cache_clear()

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "unauthorized"})

    try:
        out = search_web("q", transport=httpx.MockTransport(handler))
        assert out.startswith("联网搜索失败")
        assert "401" in out or "unauthorized" in out  # 原因可见
    finally:
        get_settings.cache_clear()


def test_empty_key_returns_unconfigured_without_request(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    monkeypatch.delenv("RAGBASE_SEARCH_API_KEY", raising=False)
    get_settings.cache_clear()

    def handler(req: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("空 key 不应发请求")

    try:
        out = search_web("q", transport=httpx.MockTransport(handler))
        assert out.startswith("联网搜索未配置")
    finally:
        get_settings.cache_clear()


def test_agent_max_rounds_default(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    try:
        assert get_settings().agent_max_rounds == 8
        assert get_settings().search_provider == "tavily"
    finally:
        get_settings.cache_clear()
