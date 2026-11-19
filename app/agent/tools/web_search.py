"""联网搜索工具：可插拔 provider（分发表一行一个后端），失败永远返回文本。"""
from __future__ import annotations

from collections.abc import Callable

import httpx
from langchain_core.tools import tool

from app.core.config import get_settings

_UNCONFIGURED_TEXT = "联网搜索未配置（search_api_key 为空），无法获取网络信息"
_MAX_RESULTS = 5
_TIMEOUT = 10


def _search_tavily(query: str, api_key: str, client: httpx.Client) -> list[dict]:
    resp = client.post(
        "https://api.tavily.com/search",
        json={"api_key": api_key, "query": query, "max_results": _MAX_RESULTS},
    )
    resp.raise_for_status()  # 非 2xx → httpx.HTTPStatusError → 统一兜
    return [
        {"title": r.get("title", ""), "url": r.get("url", ""),
         "content": r.get("content", "")}
        for r in resp.json().get("results", [])
    ]


_PROVIDERS: dict[str, Callable] = {
    "tavily": _search_tavily,
}


def search_web(query: str, transport=None) -> str:
    """纯实现：可注入 transport 供测试替换 HTTP 层。"""
    s = get_settings()
    if not s.search_api_key:
        return _UNCONFIGURED_TEXT
    provider = _PROVIDERS.get(s.search_provider)
    if provider is None:
        return f"未知搜索后端: {s.search_provider}"
    try:
        results = provider(query, s.search_api_key,
                           httpx.Client(timeout=_TIMEOUT, transport=transport))
    except httpx.HTTPError as exc:
        return f"联网搜索失败: {exc}"

    if not results:
        return "联网搜索无结果"
    return "\n\n".join(
        f"[{i}] {r['title']}\n{r['content']}\n({r['url']})"
        for i, r in enumerate(results, start=1)
    )


@tool
def web_search(query: str) -> str:
    """联网搜索当前信息。当问题需要实时数据（新闻、天气、价格、最新事件等）
    而模型自身知识可能过时或不足时调用。返回带编号的资料列表。"""
    return search_web(query)
