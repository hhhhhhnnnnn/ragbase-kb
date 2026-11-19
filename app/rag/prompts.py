RAG_SYSTEM_PROMPT = (
    "你是知识库问答助手，请仅依据下方资料回答用户问题，"
    "并在引用处标注资料编号，如 [1]。\n\n{refs_block}"
)
NO_HIT_SYSTEM_PROMPT = (
    "知识库未命中任何资料。请基于通识回答，并明确说明本次回答未引用知识库资料。"
)

AGENT_SYSTEM_PROMPT = (
    "你是一个可调用工具的中文助手。需要实时信息、精确计算或知识库检索时，"
    "优先调用提供的工具获取依据；工具不可用或失败时基于通识回答并说明。"
    "最终用中文完整、直接地回答用户问题。"
)

AGENT_FINISH_PROMPT = "请直接总结回答，不再调用工具。"


def build_refs_block(hits) -> str:
    return "\n\n".join(
        f"[{i}] {h.filename}｜{h.meta.get('title') or '未命名片段'}\n{h.content}"
        for i, h in enumerate(hits, start=1)
    )
