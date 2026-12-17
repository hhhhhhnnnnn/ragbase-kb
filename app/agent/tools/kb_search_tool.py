"""知识库检索工具（P2 升级：多库融合检索版）。

P2（设计 §5.5）：agent_with_kb 模式退役——新轮次不再挂载本工具；
**resume 路径保留挂载**（历史 agent_with_kb thread 的 pending 审批必须能
resume，checkpoint 工具引用兼容）。检索闭包已升级为多库融合版：
kbs 列表经 retrieval_service.search_multi（嵌入一次、跨库统一排序）。
将来库规模扩大后启用 agentic 路由（方案 B）即基于本文件扩展。
"""
from __future__ import annotations

from typing import Optional

from langchain_core.tools import tool

from app.rag.prompts import build_refs_block
from app.services import retrieval_service

# 工具名沿用（模型可见名与前端 tool_call 帧保持一致）
KB_SEARCH_TOOL_NAME = "search_knowledge_base"


def make_kb_search_tool(kbs, session, embedder, store_factory, hits_out: list,
                        *, top_k: Optional[int] = None,
                        score_threshold: Optional[float] = None):
    """包装 retrieval_service.search_multi 为工具；kbs 为空时如实告知模型无法检索。"""

    @tool
    def search_knowledge_base(query: str) -> str:
        """在可用知识库中检索相关资料，返回带编号的引用文本。"""
        if not kbs:
            return "当前没有可用的知识库，无法检索。"
        hits = retrieval_service.search_multi(
            session, kbs, query, embedder=embedder, store_factory=store_factory,
            top_k=top_k, score_threshold=score_threshold,
        )
        hits_out.clear()  # 闭包写外层容器（不可重赋值——重赋值改的是闭包局部名）
        hits_out.extend(hits)
        return build_refs_block(hits) or "知识库未命中任何资料。"

    return search_knowledge_base
