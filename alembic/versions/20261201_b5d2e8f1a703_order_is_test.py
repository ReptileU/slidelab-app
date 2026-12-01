"""Тестовые заказы команды: orders.is_test.

Revision ID: b5d2e8f1a703
Revises: e3b7c1a9f402
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b5d2e8f1a703"
down_revision: str | None = "e3b7c1a9f402"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("orders") as b:
        b.add_column(sa.Column("is_test", sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    with op.batch_alter_table("orders") as b:
        b.drop_column("is_test")
