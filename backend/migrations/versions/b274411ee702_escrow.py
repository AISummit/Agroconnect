"""escrow table for buyer funds held until delivery confirmation

Revision ID: b274411ee702
Revises: b274411ee701
Create Date: 2026-12-14 00:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b274411ee702"
down_revision = "b274411ee701"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "escrows",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("order_id", sa.String(length=36), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reference", sa.String(length=24), nullable=False),
        sa.Column("payment_id", sa.String(length=36), sa.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True),
        sa.Column("buyer_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("farmer_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=8), nullable=False, server_default="NGN"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("held_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("release_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_by", sa.String(length=36), nullable=True),
        sa.Column("refunded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("release_basis", sa.String(length=80), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_escrows_order_id", "escrows", ["order_id"], unique=True)
    op.create_index("ix_escrows_reference", "escrows", ["reference"], unique=True)
    op.create_index("ix_escrows_buyer_id", "escrows", ["buyer_id"])
    op.create_index("ix_escrows_farmer_id", "escrows", ["farmer_id"])
    op.create_index("ix_escrows_status", "escrows", ["status"])


def downgrade() -> None:
    op.drop_index("ix_escrows_status", table_name="escrows")
    op.drop_index("ix_escrows_farmer_id", table_name="escrows")
    op.drop_index("ix_escrows_buyer_id", table_name="escrows")
    op.drop_index("ix_escrows_reference", table_name="escrows")
    op.drop_index("ix_escrows_order_id", table_name="escrows")
    op.drop_table("escrows")
