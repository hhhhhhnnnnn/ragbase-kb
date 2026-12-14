"""M9 create-admin CLI：引导 admin 账号（bcrypt 哈希落库；重名报错；--password 供脚本）。"""
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.core.config import get_settings
from app.db.base import _resolve_database_url


def _db_url() -> str:
    return _resolve_database_url()  # sqlite 相对路径相对 root，而非 cwd


def _run_cli(args: list[str], input_text: str | None = None):
    import subprocess
    import sys

    root = Path(__file__).resolve().parent.parent
    env_input = input_text.encode() if input_text is not None else b""
    r = subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        capture_output=True,
        cwd=root,
        input=env_input,
        timeout=120,
    )
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


@pytest.fixture()
def _fresh_root(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    # PG 切换后 ROOT config.yaml 指向 PostgreSQL——CLI 子进程（cwd=root）会读到它，
    # 把账号写进真实 PG 库。环境变量优先级高于配置文件：显式压回 sqlite 保持密闭。
    monkeypatch.setenv("RAGBASE_DATABASE_URL", "sqlite:///./data/ragbase.db")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_create_admin_with_flag_persists(_fresh_root):
    code, out = _run_cli(["create-admin", "boss", "--password", "s3cret!"])
    assert code == 0, out
    engine = sa.create_engine(_db_url())
    with engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT username, is_admin, disabled FROM \"user\" WHERE username='boss'")
        ).fetchone()
    assert row == ("boss", True, False)  # 恒为 admin、未停用


def test_duplicate_username_fails(_fresh_root):
    _run_cli(["create-admin", "boss", "--password", "x"])
    code, out = _run_cli(["create-admin", "boss", "--password", "y"])
    assert code != 0


def test_password_not_stored_in_plaintext(_fresh_root):
    _run_cli(["create-admin", "boss", "--password", "s3cret!"])
    engine = sa.create_engine(_db_url())
    with engine.connect() as conn:
        h = conn.execute(sa.text("SELECT password_hash FROM \"user\" WHERE username='boss'")).scalar()
    assert h != "s3cret!"
    assert h.startswith(("$2", "$argon"))  # bcrypt/argon2 哈希格式
