"""user-ownership：归属列迁移（M9b）。

Revision ID: f91b02ef2e99
Revises: 6623a867c938
Create Date: 2026-12-01 16:00:53.645955

SQLite 无法 ALTER 加约束，batch 反射对无名旧约束不可靠——按 baseline 精确 schema 原表重建。
user_id 一律 INTEGER NOT NULL DEFAULT 0（0 = 系统托管；NULL 在复合唯一里互不相斥会废掉约束，
故弃用 NULL+FK 方案，见台账裁定），存量行全部落 0，不做回填。

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'f91b02ef2e99'
down_revision: Union[str, Sequence[str], None] = '6623a867c938'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("ALTER TABLE conversation ADD COLUMN user_id INTEGER NOT NULL DEFAULT 0")

    op.execute(
        """
        CREATE TABLE kb_new (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            name VARCHAR(100) NOT NULL,
            user_id INTEGER NOT NULL DEFAULT 0,
            description TEXT NOT NULL,
            embed_model VARCHAR(100) NOT NULL,
            create_time DATETIME NOT NULL,
            CONSTRAINT uq_kb_name_user UNIQUE (name, user_id)
        )
        """
    )
    op.execute(
        "INSERT INTO kb_new (id, name, user_id, description, embed_model, create_time) "
        "SELECT id, name, 0, description, embed_model, create_time FROM kb"
    )
    op.execute("DROP TABLE kb")
    op.execute("ALTER TABLE kb_new RENAME TO kb")

    op.execute(
        """
        CREATE TABLE mcp_new (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            server_name VARCHAR(100) NOT NULL,
            user_id INTEGER NOT NULL DEFAULT 0,
            transport VARCHAR(20) NOT NULL,
            command VARCHAR(255),
            args_json JSON,
            url VARCHAR(500),
            headers_json JSON,
            env_json JSON,
            cwd VARCHAR(255),
            timeout INTEGER NOT NULL,
            enabled BOOLEAN NOT NULL,
            description TEXT,
            CONSTRAINT uq_mcp_server_user UNIQUE (server_name, user_id)
        )
        """
    )
    op.execute(
        "INSERT INTO mcp_new (id, server_name, user_id, transport, command, args_json, url, "
        "headers_json, env_json, cwd, timeout, enabled, description) "
        "SELECT id, server_name, 0, transport, command, args_json, url, headers_json, env_json, "
        "cwd, timeout, enabled, description FROM mcp_connection"
    )
    op.execute("DROP TABLE mcp_connection")
    op.execute("ALTER TABLE mcp_new RENAME TO mcp_connection")


def downgrade() -> None:
    """Downgrade schema（user_id 数据丢弃，回到 M8 全局唯一名形态）。"""
    op.execute(
        """
        CREATE TABLE kb_old (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            name VARCHAR(100) NOT NULL,
            description TEXT NOT NULL,
            embed_model VARCHAR(100) NOT NULL,
            create_time DATETIME NOT NULL,
            CONSTRAINT uq_kb_name UNIQUE (name)
        )
        """
    )
    op.execute(
        "INSERT INTO kb_old (id, name, description, embed_model, create_time) "
        "SELECT id, name, description, embed_model, create_time FROM kb"
    )
    op.execute("DROP TABLE kb")
    op.execute("ALTER TABLE kb_old RENAME TO kb")

    op.execute(
        """
        CREATE TABLE mcp_old (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            server_name VARCHAR(100) NOT NULL,
            transport VARCHAR(20) NOT NULL,
            command VARCHAR(255),
            args_json JSON,
            url VARCHAR(500),
            headers_json JSON,
            env_json JSON,
            cwd VARCHAR(255),
            timeout INTEGER NOT NULL,
            enabled BOOLEAN NOT NULL,
            description TEXT,
            CONSTRAINT uq_mcp_server_name UNIQUE (server_name)
        )
        """
    )
    op.execute(
        "INSERT INTO mcp_old (id, server_name, transport, command, args_json, url, headers_json, "
        "env_json, cwd, timeout, enabled, description) "
        "SELECT id, server_name, transport, command, args_json, url, headers_json, env_json, "
        "cwd, timeout, enabled, description FROM mcp_connection"
    )
    op.execute("DROP TABLE mcp_connection")
    op.execute("ALTER TABLE mcp_old RENAME TO mcp_connection")

    op.execute("ALTER TABLE conversation DROP COLUMN user_id")  # SQLite 3.35+ 支持
