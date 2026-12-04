"""ragbase 管理命令行：create-admin 引导 admin 账号（M9）。"""
from __future__ import annotations

import argparse
import getpass
import sys

import bcrypt
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.base import Base, get_engine, init_db
from app.db.models import User


def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")


def create_admin(username: str, password: str) -> int:
    """创建 admin 账号；重名返回 1。"""
    init_db()
    with Session_() as session:
        user = User(
            username=username,
            password_hash=_hash_password(password),
            is_admin=True,
        )
        session.add(user)
        try:
            session.commit()
        except IntegrityError:
            print(f"错误：用户名已存在：{username}", file=sys.stderr)
            return 1
    print(f"已创建 admin 账号：{username}")
    return 0


def Session_():
    from sqlalchemy.orm import Session

    return Session(get_engine())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="ragbase 管理命令")
    sub = parser.add_subparsers(dest="command", required=True)

    p_admin = sub.add_parser("create-admin", help="创建 admin 账号")
    p_admin.add_argument("username", help="用户名")
    p_admin.add_argument("--password", help="密码（缺省交互输入，供脚本使用）")

    args = parser.parse_args(argv)
    settings = get_settings()
    if args.command == "create-admin":
        password = args.password
        if not password:
            password = getpass.getpass(f"为 {args.username} 设置密码：")
            confirm = getpass.getpass("再输一遍确认：")
            if password != confirm:
                print("错误：两次输入不一致", file=sys.stderr)
                return 1
        if not password:
            print("错误：密码不能为空", file=sys.stderr)
            return 1
        if not (args.password or sys.stdin.isatty()):
            # 非交互且未给 --password：避免挂死
            print("错误：非交互环境必须使用 --password", file=sys.stderr)
            return 2
        return create_admin(args.username, password)
    return 2  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
