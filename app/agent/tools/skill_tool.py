"""load_skill 工具（P3 计划 Task 7，design §5.2 两段式注入）。

system 只注入启用技能的「名称+描述」清单；模型判断当前任务需要某技能时，
调用本工具把该技能的 content 全文加载进上下文再执行——上下文成本 O(技能数)
行清单 + 按需一份正文，且调用序列落 tool_calls_json 可追溯。

闭包持有启用技能的 {name: content}（chat 接线按当前用户 enabled 集构造）；
未命中/已停用返回引导文本（列出可用名），模型自愈——resume 场景下工具按
resume 时刻的启用集重挂，清单可能轻微过期，正是靠这个引导文本收敛。
"""
from langchain_core.tools import BaseTool, tool

from app.db.models import Skill


def make_load_skill_tool(skills: list[Skill]) -> BaseTool:
    """按（当前用户的）启用技能集构造 load_skill 工具。"""
    pool = {s.name: s.content for s in skills}
    available = "、".join(pool) or "（无）"

    @tool
    def load_skill(name: str) -> str:
        """加载一个技能的完整内容。当任务匹配技能清单中的某项时调用本工具，
        读取全文后按其步骤执行；name 必须与清单中的技能名完全一致。"""
        content = pool.get(name)
        if content is None:
            return (
                f"未找到技能「{name}」（不存在或已停用）。"
                f"当前可用技能：{available}。请改用清单中的技能名重试，"
                "或在没有匹配技能时直接按通用方法完成任务。"
            )
        return content

    return load_skill
