"""种子管理员（PG 切换 plan Task 3）：users 表为空时插入 admin/admin；幂等可重复执行。

用法：.venv\\Scripts\\python.exe scripts\\seed_admin.py [--username admin] [--password admin]
先 init_db（空库建表+stamp），再按 users 行数决定是否插入——非空即跳过，不覆盖既有账号。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    ap = argparse.ArgumentParser(description="users 表为空时种入管理员账号")
    ap.add_argument("--username", default="admin")
    ap.add_argument("--password", default="admin")
    args = ap.parse_args()

    from sqlalchemy import func, select

    from app.db.base import get_engine, init_db
    from app.db.models import User
    from app.security import hash_password

    init_db()  # 空库建表 + stamp head（幂等）
    with __import__("app.db.base", fromlist=["Session"]).Session(get_engine()) as session:
        total = session.scalar(select(func.count()).select_from(User)) or 0
        if total:
            print(f"users 表已有 {total} 行：跳过种子（不覆盖既有账号）")
            return 0
        session.add(User(username=args.username,
                         password_hash=hash_password(args.password), is_admin=True))
        session.commit()
        print(f"已创建管理员：{args.username}（重启服务后即可登录）")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
