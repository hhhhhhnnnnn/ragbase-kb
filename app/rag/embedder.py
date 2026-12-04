"""OpenAI 兼容 Embedding 客户端。"""
from __future__ import annotations

import httpx


class EmbeddingError(Exception):
    """Embedding 上游失败（网络 / HTTP / 响应格式），摄取层统一映射为 502。"""


class OpenAIEmbeddingClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        batch_size: int = 16,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.batch_size = batch_size
        self.timeout = timeout
        self._client = httpx.Client(timeout=timeout, transport=transport)
        self._url = self.base_url + "/embeddings"  # 显式拼接，避开 httpx base_url 合并规则

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            vectors.extend(self._request(batch))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.embed_texts([text])[0]

    def _request(self, batch: list[str]) -> list[list[float]]:
        try:
            resp = self._client.post(
                self._url,
                json={"model": self.model, "input": batch},
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
            )
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"embedding 请求失败: {exc}") from exc

        if resp.status_code != 200:
            raise EmbeddingError(
                f"embedding api {resp.status_code}: {resp.text[:200]}"
            )

        try:
            data = resp.json()["data"]
            return [item["embedding"] for item in data]
        except (KeyError, TypeError, ValueError, AttributeError) as exc:  # 含 JSON 解析失败
            raise EmbeddingError(f"embedding 响应格式异常: {exc}") from exc
