"""load_skill 工具测试（P3 计划 Task 7，design §5.2 两段式注入）。

闭包持有启用技能 {name: content}；命中返回全文；未命中/已停用返回引导文本
（含可用技能名，模型自愈）；空池同样可构造（chat 接线在无技能时不挂工具，
但工具必须容错）。"""
import pytest

from app.agent.tools.skill_tool import make_load_skill_tool
from app.db.models import Skill


@pytest.fixture()
def rows():
    return [
        Skill(user_id=1, id=1, name="deploy", description="部署排障", content="## 排查顺序\n1. 端口"),
        Skill(user_id=1, id=2, name="weekly", description="周报生成", content="三段式输出"),
    ]


def test_tool_name(rows):
    assert make_load_skill_tool(rows).name == "load_skill"


def test_hit_returns_full_content(rows):
    tool = make_load_skill_tool(rows)
    out = tool.invoke({"name": "deploy"})
    assert "排查顺序" in out and "端口" in out


def test_load_skill_miss_returns_guidance(rows):
    """未命中（或已停用——闭包里没有）返回引导文本并列出可用名，模型自愈。"""
    tool = make_load_skill_tool(rows[:1])  # 只挂 deploy：weekly 已停用的模拟
    out = tool.invoke({"name": "weekly"})
    assert "deploy" in out, "引导文本列出可用技能名"
    assert "weekly" in out or "未找到" in out


def test_load_skill_empty_pool_guidance():
    tool = make_load_skill_tool([])
    out = tool.invoke({"name": "anything"})
    assert "没有" in out or "未找到" in out or "可用" in out
