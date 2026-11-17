"""中文递归分割器：标题分节 → 分隔符递归切单元 → 整单元打包（单元级重叠）。"""
from __future__ import annotations

import re
from dataclasses import dataclass

_HEADING_RE = re.compile(r"^(#{1,6}\s+.*)$")
_SEPARATORS = ("\n\n", "\n", "。", "！", "？", "；", "，", " ")


@dataclass
class Chunk:
    content: str
    meta: dict


def split_text(
    text: str,
    *,
    chunk_size: int = 750,
    chunk_overlap: int = 150,
    title_enhance: bool = False,
) -> list[Chunk]:
    """把全文切成 chunk_size 以内的块；重叠以整单元（句/行）为单位共享。"""
    if chunk_size <= 0 or chunk_overlap <= 0 or chunk_overlap >= chunk_size:
        raise ValueError("需要 0 < chunk_overlap < chunk_size")

    chunks: list[Chunk] = []
    title = ""
    body: list[str] = []
    for line in text.split("\n"):
        m = _HEADING_RE.match(line)
        if m:
            if body:
                chunks.extend(_emit(title, "\n".join(body), chunk_size, chunk_overlap, title_enhance))
            title = m.group(1).lstrip("#").strip()
            body = []
            if not title_enhance:
                body.append(line)  # 不启用标题增强时，标题行按普通内容保留
        else:
            body.append(line)
    if body:
        chunks.extend(_emit(title, "\n".join(body), chunk_size, chunk_overlap, title_enhance))
    return chunks


def _emit(
    title: str, body: str, size: int, overlap: int, enhance: bool
) -> list[Chunk]:
    out: list[Chunk] = []
    for piece in _pack(_split_units(body, size), size, overlap):
        content, meta = piece, {}
        if enhance and title:
            content = f"# {title}\n\n{piece}"
            meta = {"title": title}
        out.append(Chunk(content=content, meta=meta))
    return out


def _split_units(text: str, size: int, sep_idx: int = 0) -> list[str]:
    """按分隔符优先级递归切分，单元都 ≤ size；无分隔符可用时连续硬切（join==原文）。"""
    if len(text) <= size:
        return [text]
    for idx in range(sep_idx, len(_SEPARATORS)):
        sep = _SEPARATORS[idx]
        if sep not in text:
            continue
        parts = text.split(sep)
        units = [p + sep for p in parts[:-1]]
        if parts[-1]:
            units.append(parts[-1])
        units = [u for u in units if u]
        # 有单元仍超长 → 对该单元用下一级分隔符递归
        return [
            sub
            for u in units
            for sub in (_split_units(u, size, idx + 1) if len(u) > size else [u])
        ]
    return [text[i : i + size] for i in range(0, len(text), size)]


def _pack(units: list[str], size: int, overlap: int) -> list[str]:
    """整单元贪心打包；换块时回退总长 ≥ overlap 的完整单元作为新块开头。"""
    out: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for u in units:
        if cur and cur_len + len(u) > size:
            out.append("".join(cur))
            tail: list[str] = []
            tail_len = 0
            for prev in reversed(cur):
                tail.insert(0, prev)
                tail_len += len(prev)
                if tail_len >= overlap:
                    break
            # 回退单元放不下时逐个丢弃；全部放不下则本边界无重叠（连续硬切）
            while tail and tail_len + len(u) > size:
                tail_len -= len(tail.pop(0))
            cur, cur_len = tail, tail_len
        cur.append(u)
        cur_len += len(u)
    if cur:
        out.append("".join(cur))
    return out
