"""PG 数据导出（部署迁移用）：生成可在服务器用 psql 恢复的 COPY 格式 SQL。

用法：.venv\\Scripts\\python.exe scripts/dump_db_for_deploy.py [-o ragbase-db.sql]

- 连接参数取自 config.yaml 的 database_url（密钥不经命令行）
- 表清单 = 应用 metadata（依赖序）+ 库里存在但不在 metadata 的业务表（如 kb_vectors，
  该表由 alembic 迁移创建、不在 models.py）
- 输出 COPY ... FROM stdin 文本格式 + serial 序列 setval；**schema 不导出**——
  服务器由 alembic upgrade head 自建，本文件只装数据
- 恢复：docker compose exec -T db psql -U ragbase -d ragbase < ragbase-db.sql
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg

from app.core.config import get_settings
from app.db import models  # noqa: F401  注册全部表进 metadata
from app.db.base import Base


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", default="ragbase-db.sql")
    args = ap.parse_args()

    url = get_settings().database_url
    dsn = url.replace("postgresql+psycopg://", "postgresql://", 1)

    meta_tables = {t.name: t for t in Base.metadata.sorted_tables}
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name <> 'alembic_version' "
            "ORDER BY table_name")
        db_tables = {r[0] for r in cur.fetchall()}
        # 顺序：metadata 依赖序在前，再补 metadata 外的业务表（kb_vectors 等）
        ordered = [t.name for t in Base.metadata.sorted_tables if t.name in db_tables]
        ordered += sorted(db_tables - set(meta_tables))

        out: list[str] = [
            "-- ragbase 数据导出（COPY 格式；schema 由服务器 alembic 自建，本文件只装数据）",
            "-- 恢复：docker compose exec -T db psql -U ragbase -d ragbase - < ragbase-db.sql",
            "SET client_encoding = 'UTF8';",
        ]
        counts: list[tuple[str, int]] = []
        for name in ordered:
            if name in meta_tables:
                cols = [c.name for c in meta_tables[name].columns]
            else:
                cur.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name=%s "
                    "ORDER BY ordinal_position", (name,))
                cols = [r[0] for r in cur.fetchall()]
            collist = ", ".join(cols)
            # 先判列再查序列：复合主键表（aiui_feedback）没有 id 列，直接查会 UndefinedColumn
            has_seq = False
            if "id" in cols:
                cur.execute("SELECT pg_get_serial_sequence(%s, 'id') IS NOT NULL", (name,))
                has_seq = bool(cur.fetchone()[0])

            lines: list[str] = []
            with conn.cursor() as c2:
                with c2.copy(f"COPY public.{name} ({collist}) TO STDOUT") as copy:
                    for block in copy:
                        lines.append(block if isinstance(block, str)
                                     else bytes(block).decode("utf-8"))

            out.append(f"\n-- ===== {name} =====")
            out.append(f"COPY public.{name} ({collist}) FROM stdin;")
            out.extend(lines)
            out.append("\\.")
            if has_seq:
                out.append(
                    f"SELECT setval(pg_get_serial_sequence('public.{name}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM public.{name}), 1), true);")

            cur.execute(f"SELECT COUNT(*) FROM public.{name}")
            counts.append((name, cur.fetchone()[0]))

        Path(args.out).write_text("\n".join(out) + "\n", encoding="utf-8")

    print(f"dump written: {args.out}")
    for name, n in counts:
        print(f"  {name}: {n} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
