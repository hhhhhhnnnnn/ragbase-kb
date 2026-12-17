"""FAISS 索引 → pgvector 迁移脚本（P2 计划 Task 6，设计 §5.7）。

用法：
    python scripts/migrate_faiss_to_pgvector.py            # 实际迁移
    python scripts/migrate_faiss_to_pgvector.py --dry-run  # 只打印每库计数，不写入

前置（设计 §5.8 runbook）：vector_backend=pgvector 可用（表已建/扩展已装）；
无活跃摄取（P2 终审 I3：查 DB kb_file pending/processing 行——跨进程可靠，
本脚本是独立进程，进程内注册表永远为空，不能作为前置依据）。
幂等（P2 终审 I4）：每库整库替换（单事务先 DELETE kb_id 再 INSERT），
以 FAISS 为准——目标库残留旧行/源库变空都会被清掉，重跑安全。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import faiss

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import get_settings  # noqa: E402
from app.rag.vectorstore import FaissVectorStore  # noqa: E402


def collect_vectors(kb_dir: Path) -> list[tuple[int, list[float]]]:
    """读单个 FAISS 索引的全部 (id, vec)。目录缺失/空索引/损坏 → 返回 []（跳过不炸）。

    IndexIDMap2.id_map 取 id 序列；内层 IndexFlatL2 用 reconstruct_n 取全部向量
    （IDMap2 对 reconstruct 有 id 映射，但按序号 0..n-1 取内层原始向量更直接）。
    P2 终审 I5：FaissVectorStore 构造即 faiss.read_index——必须在异常保护内。
    """
    try:
        store = FaissVectorStore(kb_dir)
        if store.index is None or store.index.ntotal == 0:
            return []
        ids = [int(i) for i in faiss.vector_to_array(store.index.id_map).tolist()]
        inner = faiss.downcast_index(store.index.index)
        n, d = int(inner.ntotal), int(inner.d)
        arr = inner.reconstruct_n(0, n)  # (n, d) float32
        return [(rid, [float(x) for x in arr[i]]) for i, rid in enumerate(ids)]
    except Exception as exc:
        print(f"warn: read {kb_dir} failed ({type(exc).__name__}: {exc}) — skip")
        return []


def migrate_one(engine, kb_id: int, vecs: list[tuple[int, list[float]]], dry_run: bool) -> int:
    """P2 终审 I4：整库替换（单事务）——先清 kb_id 全部行再写入，空列表 = 清空目标。"""
    if dry_run:
        return len(vecs)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM kb_vectors WHERE kb_id = :kid"), {"kid": int(kb_id)})
        if vecs:
            rows = [{"cid": int(cid), "kid": int(kb_id),
                     "vec": "[" + ",".join(repr(float(x)) for x in v) + "]"}
                    for cid, v in vecs]
            conn.execute(text(
                "INSERT INTO kb_vectors (chunk_id, kb_id, embedding) "
                "VALUES (:cid, :kid, CAST(:vec AS vector))"), rows)
    return len(vecs)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="只打印每库计数，不写入")
    args = ap.parse_args()

    s = get_settings()
    engine = create_engine(_pg_url())

    # P2 终审 I3：跨进程可靠的活跃摄取检查——直接查 DB 状态机（本进程读不到
    # 服务进程的内存注册表，import 进来的 _registry 永远为空，不能作为前置）
    active = _active_ingest_count(engine)
    if active:
        print(f"存在 {active} 个 pending/processing 摄取任务，中止（runbook 前置）"
              "——等待索引完成或停止服务后再迁移。")
        return 1

    root = s.vectorstores_dir

    # 只迁移仍存在于 DB 的库（目录残留但库已删 → 跳过并告警）
    with engine.connect() as c:
        live_ids = {int(r) for r in c.execute(text("SELECT id FROM kb")).scalars()}
        chunk_counts = dict(c.execute(text("SELECT kb_id, COUNT(*) FROM kb_chunk GROUP BY kb_id")).all())

    total = 0
    for kb_dir in sorted(root.iterdir()):
        if not kb_dir.name.isdigit():
            print(f"跳过非数字目录: {kb_dir.name}")
            continue
        kb_id = int(kb_dir.name)
        if kb_id not in live_ids:
            print(f"告警：目录 {kb_id} 无对应 KB 行（库已删）——跳过")
            continue
        vecs = collect_vectors(kb_dir)
        n_chunk = chunk_counts.get(kb_id, 0)
        if len(vecs) != n_chunk:
            print(f"告警：kb={kb_id} FAISS 向量 {len(vecs)} ≠ kb_chunk 行 {n_chunk}（以 FAISS 为准迁入）")
        n = migrate_one(engine, kb_id, vecs, args.dry_run)
        total += n
        print(f"kb={kb_id}: {'[dry-run] ' if args.dry_run else ''}迁入 {n} 向量")
    print(f"{'[dry-run] ' if args.dry_run else ''}合计 {total} 向量" + ("（未写入）" if args.dry_run else ""))
    return 0


def _active_ingest_count(engine) -> int:
    """kb_file 状态机中未完成的摄取数（pending/processing）。"""
    with engine.connect() as c:
        return int(c.execute(text(
            "SELECT COUNT(*) FROM kb_file WHERE status IN ('pending', 'processing')"
        )).scalar())


def _pg_url() -> str:
    url = get_settings().database_url
    if url.startswith("postgresql+psycopg://"):
        return url
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


if __name__ == "__main__":
    raise SystemExit(main())
