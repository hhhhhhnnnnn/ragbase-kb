"""agent_with_kb 的知识库检索工具（v1 agent_service._make_kb_search_tool 移植，语义不变）。

裁定 1：agent_with_kb 无前置检索——kb_search 是模型自主调用的工具；
hits 写入外层容器（最后一次胜出），由 chat 层落库 refs_json。
"""
from __future__ import annotations

from typing import Optional

from langchain_core.tools import tool

from app.rag.prompts import build_refs_block
from app.services import retrieval_service

# 工具名沿用 v1（模型可见名与前端 tool_call 帧保持一致）
KB_SEARCH_TOOL_NAME = "search_knowledge_base"


def make_kb_search_tool(kb, session, embedder, store_factory, hits_out: list,
                        *, top_k: Optional[int] = None,
                        score_threshold: Optional[float] = None):
    """包装 retrieval_service.search 为工具；kb=None 时如实告知模型无法检索。"""

    @tool
    def search_knowledge_base(query: str) -> str:
        """在当前会话绑定的知识库中检索相关资料，返回带编号的引用文本。"""
        if kb is None:
            return "当前会话未绑定知识库，无法检索。"
        hits = retrieval_service.search(
            session, kb, query, embedder=embedder, store=store_factory(kb.id),
            top_k=top_k, score_threshold=score_threshold,
        )
        hits_out.clear()  # 闭包写外层容器（不可重赋值——重赋值改的是闭包局部名）
        hits_out.extend(hits)
        return build_refs_block(hits) or "知识库未命中任何资料。"

    return search_knowledge_base
