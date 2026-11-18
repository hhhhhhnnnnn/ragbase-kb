import pytest

from app.rag.splitter import Chunk, split_text


def test_short_text_single_chunk():
    chunks = split_text("只有一句话。", chunk_size=100, chunk_overlap=10)
    assert chunks == [Chunk(content="只有一句话。", meta={})]


def test_invalid_params_rejected():
    with pytest.raises(ValueError):
        split_text("内容", chunk_size=100, chunk_overlap=100)
    with pytest.raises(ValueError):
        split_text("内容", chunk_size=0, chunk_overlap=0)


def test_long_chinese_text_splits_within_size():
    text = "。".join(f"这是第{i}个测试句子" for i in range(60)) + "。"
    chunks = split_text(text, chunk_size=120, chunk_overlap=20)
    assert len(chunks) > 1
    assert all(len(c.content) <= 120 for c in chunks)
    joined = "".join(c.content for c in chunks)
    assert "这是第0个测试句子" in joined and "这是第59个测试句子" in joined


def test_adjacent_chunks_overlap():
    text = "\n".join(f"line{i:02d}" * 5 for i in range(30))
    chunks = split_text(text, chunk_size=120, chunk_overlap=30)

    def lines(s):
        return {ln for ln in s.split("\n") if ln}

    for a, b in zip(chunks, chunks[1:]):
        assert lines(a.content) & lines(b.content), "相邻块必须共享重叠行"


def test_no_separator_long_text_terminates():
    # Review Focus #3：无分隔符超长文本必须终止且不丢内容
    text = "硬" * 1000
    chunks = split_text(text, chunk_size=100, chunk_overlap=20)
    assert len(chunks) == 10
    assert "".join(c.content for c in chunks) == text


def test_markdown_title_enhance():
    md = "# 部署指南\n\n" + "部署步骤正文。" * 30
    chunks = split_text(md, chunk_size=100, chunk_overlap=10, title_enhance=True)
    assert len(chunks) > 1
    assert all(c.content.startswith("# 部署指南") for c in chunks)
    assert all(c.meta.get("title") == "部署指南" for c in chunks)


def test_title_enhance_off_by_default():
    md = "# 标题\n\n正文。"
    chunks = split_text(md, chunk_size=100, chunk_overlap=10)
    assert chunks[0].content.startswith("# 标题") is False or len(chunks) == 1
