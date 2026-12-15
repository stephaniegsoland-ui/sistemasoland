"""create peajes table

Revision ID: 20261215_create_peajes
Revises: 20261214_company_constraints
Create Date: 2026-12-15

"""
from alembic import op
import sqlalchemy as sa


revision = "20261215_create_peajes"
down_revision = "20261214_company_constraints"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "peajes",
        sa.Column("id", sa.CHAR(32), nullable=False),
        sa.Column("driver", sa.String(length=255), nullable=False),
        sa.Column("vehicle", sa.String(length=255), nullable=True),
        sa.Column("plate", sa.String(length=255), nullable=True),
        sa.Column("route", sa.String(length=255), nullable=True),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("date", sa.String(length=255), nullable=True),
        sa.Column("type", sa.String(length=255), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("file_path", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=255), nullable=False),
        sa.Column("created_by", sa.CHAR(32), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("peajes")
