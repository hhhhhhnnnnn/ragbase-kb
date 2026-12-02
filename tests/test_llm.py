import pytest
from langchain_core.messages import AIMessageChunk

from app.agent.tools.calculator_tool import calculator
from app.agent.tools.time_tool import get_current_time
from app.llm import ChatError, OpenAIChatClient
from tests.fakes import FakeChat


class StubLC:
    """langchain 客户端的测试替身：有 .stream(消息列表) 即鸭子兼容。"""

    def __init__(self, tokens=("你", "好"), error=False):
        self.tokens = list(tokens)
        self.error = error
        self.captured = []

    def stream(self, messages):
        self.captured.append(list(messages))
        if self.error:
            raise RuntimeError("llm down")
        for t in self.tokens:
            yield t


def _client(lc):
    return OpenAIChatClient(base_url="http://t/v1", api_key="sk-test", model="glm-x",
                            lc_client=lc)


def test_stream_converts_messages_and_yields_deltas():
    lc = StubLC(tokens=("你", "好"))
    out = list(_client(lc).stream([
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "问"},
    ]))
    assert out == ["你", "好"]
    msgs = lc.captured[0]
    assert msgs[0].content == "sys"   # system → SystemMessage
    assert msgs[1].content == "问"    # user → HumanMessage


def test_llm_failure_wrapped():
    # stream 是生成器：异常在迭代时才抛出，必须消费它
    with pytest.raises(ChatError, match="llm down"):
        list(_client(StubLC(error=True)).stream([{"role": "user", "content": "x"}]))


def test_empty_tokens_yields_nothing():
    assert list(_client(StubLC(tokens=[])).stream([{"role": "user", "content": "x"}])) == []


def test_stream_with_real_aimessagechunk_yields_text_not_repr():
    # 真实 ChatOpenAI 流产出 AIMessageChunk 对象：str(chunk) 是 repr 不是文本
    # （M3 接真实端点时现形的 bug 的回归钉——替身必须用真对象，纯字符串替身测不出）
    class ChunkLC:
        def stream(self, messages):
            yield AIMessageChunk(content="")
            yield AIMessageChunk(content="你")
            yield AIMessageChunk(content="好")

    out = list(_client(ChunkLC()).stream([{"role": "user", "content": "x"}]))
    assert out == ["你", "好"]          # 空 chunk 不产出；文本是 content 不是 repr
    assert all("additional_kwargs" not in t for t in out)


# ---------- stream_with_tools（Task 3） ----------

class _StubBound:
    def __init__(self, chunks, error=False):
        self._chunks = list(chunks)
        self._error = error

    def stream(self, messages):
        if self._error:
            raise RuntimeError("llm down")
        return iter(self._chunks)


class StubLCWithTools(StubLC):
    """支持 bind_tools 的替身：记录绑定的工具名单，返回固定 chunk 序列。"""

    def __init__(self, chunks=(), bound_error=False, **kw):
        super().__init__(**kw)
        self._chunks = list(chunks)
        self._bound_error = bound_error
        self.bound_with = None

    def bind_tools(self, tools):
        self.bound_with = [t.name for t in tools]
        return _StubBound(self._chunks, error=self._bound_error)


def _tc_chunk(name, args_json, id_, index):
    """模拟一个 OpenAI 工具调用流式片段（type=tool_call_chunk）。"""
    return AIMessageChunk(content="", tool_call_chunks=[{
        "name": name, "args": args_json, "id": id_,
        "index": index, "type": "tool_call_chunk",
    }])


def _drain(gen):
    """消费生成器：返回 (增量列表, 生成器返回值)。"""
    deltas = []
    try:
        while True:
            deltas.append(next(gen))
    except StopIteration as stop:
        return deltas, stop.value


def test_stream_with_tools_pure_text_returns_final_aimessage():
    lc = StubLCWithTools(chunks=[AIMessageChunk(content="你"), AIMessageChunk(content="好")])
    deltas, final = _drain(_client(lc).stream_with_tools(
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "问"}],
        [calculator],
    ))
    assert deltas == ["你", "好"]                    # 增量，不是累积量
    assert final.content == "你好"                   # 返回值：合并后的 AIMessage
    assert final.tool_calls == []
    assert lc.bound_with == ["calculator"]           # 工具确实传给了 bind_tools


def test_stream_with_tools_merges_dual_tool_calls():
    # RF#1：同一工具的 args 跨 chunk（index=0）+ 第二个工具（index=1），按 index 合并
    lc = StubLCWithTools(chunks=[
        AIMessageChunk(content="让我算一下并查查。"),
        _tc_chunk("calculator", '{"expression": "(2+3)', "call_1", 0),
        _tc_chunk("", '*4"}', None, 0),
        _tc_chunk("web_search", '{"query": "今天天气"}', "call_2", 1),
    ])
    deltas, final = _drain(_client(lc).stream_with_tools(
        [{"role": "user", "content": "算 (2+3)*4 并查天气"}], [calculator, get_current_time]))
    assert deltas == ["让我算一下并查查。"]           # tool_call chunk 不产出文本增量
    assert final.tool_calls == [
        {"name": "calculator", "args": {"expression": "(2+3)*4"}, "id": "call_1",
         "type": "tool_call"},
        {"name": "web_search", "args": {"query": "今天天气"}, "id": "call_2",
         "type": "tool_call"},
    ]


def test_stream_with_tools_empty_stream_returns_empty_aimessage():
    deltas, final = _drain(_client(StubLCWithTools(chunks=[])).stream_with_tools(
        [{"role": "user", "content": "x"}], [calculator]))
    assert deltas == []
    assert final.content == ""
    assert final.tool_calls == []


def test_stream_with_tools_failure_wrapped():
    lc = StubLCWithTools(bound_error=True)
    gen = _client(lc).stream_with_tools([{"role": "user", "content": "x"}], [calculator])
    with pytest.raises(ChatError, match="llm down"):
        _drain(gen)


def test_fake_chat_tool_script_then_plain_text_fallback():
    """FakeChat 脚本模式自测：第一轮返回工具调用，耗尽后转纯文本。"""
    fc = FakeChat(tokens=("直接", "回答"),
                  tool_script=[{"name": "calculator",
                                "arguments": {"expression": "1+1"}}])
    deltas1, final1 = _drain(fc.stream_with_tools([{"role": "user", "content": "q"}],
                                                  [calculator]))
    assert deltas1 == []                              # 脚本轮无文本增量
    assert final1.tool_calls == [{
        "name": "calculator", "args": {"expression": "1+1"},
        "id": "call_1", "type": "tool_call",
    }]
    deltas2, final2 = _drain(fc.stream_with_tools([{"role": "user", "content": "q"}],
                                                  [calculator]))
    assert deltas2 == ["直接", "回答"]                # script 耗尽 → 纯文本流
    assert final2.content == "直接回答" and final2.tool_calls == []
    assert fc.captured_tools == [["calculator"], ["calculator"]]
    assert fc.captured[0][0]["content"] == "q"        # messages 快照可用
