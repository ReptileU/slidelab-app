"""Postgres: числовые колонки баллов, приглашений и скидки — BIGINT, как в моделях

Миграции баллов и приглашений создали эти колонки как INTEGER, а модели ждут BIGINT,
из-за этого проверка `alembic check` в CI находила расхождение. На SQLite ничего не меняет.

Revision ID: f2a6c8d4e1b9
Revises: b5d2e8f1a703
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2a6c8d4e1b9"
down_revision: str | None = "b5d2e8f1a703"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BIGINT = {
    "orders": ["discount_pct"],
    "points_ledger": ["id", "user_id", "delta", "order_id", "payment_id"],
    "referrals": ["id", "inviter_id", "friend_id", "points"],
    "users": ["points", "discount_pct"],
}


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, cols in BIGINT.items():
        for col in cols:
            op.alter_column(table, col, type_=sa.BigInteger())


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, cols in BIGINT.items():
        for col in cols:
            op.alter_column(table, col, type_=sa.Integer())
