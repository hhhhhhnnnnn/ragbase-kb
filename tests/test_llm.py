import pytest

from app.llm import ChatError, OpenAIChatClient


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
