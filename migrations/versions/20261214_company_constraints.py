"""company constraints and deletion behavior

Revision ID: 20261214_company_constraints
Revises:
Create Date: 2026-12-14

"""
from alembic import op
import sqlalchemy as sa


revision = "20261214_company_constraints"
down_revision = None
branch_labels = None
depends_on = None


def _foreign_key_name(bind, table_name: str, column_name: str) -> str | None:
    for foreign_key in sa.inspect(bind).get_foreign_keys(table_name):
        if foreign_key["constrained_columns"] == [column_name]:
            return foreign_key["name"]
    return None


def _deduplicate_rifs(bind) -> None:
    if bind.dialect.name == "mysql":
        bind.execute(sa.text(
            "CREATE TEMPORARY TABLE company_rif_keep AS "
            "SELECT rif, MIN(id) AS keep_id FROM companies "
            "WHERE rif IS NOT NULL GROUP BY rif HAVING COUNT(*) > 1"
        ))
        bind.execute(sa.text(
            "UPDATE companies c JOIN company_rif_keep k ON c.rif = k.rif "
            "SET c.rif = NULL WHERE c.id <> k.keep_id"
        ))
        bind.execute(sa.text("DROP TEMPORARY TABLE company_rif_keep"))
        return

    rows = bind.execute(sa.text(
        "SELECT id, rif FROM companies WHERE rif IS NOT NULL ORDER BY created_at, id"
    )).fetchall()
    seen: set[str] = set()
    for row in rows:
        rif = str(row.rif)
        if rif in seen:
            bind.execute(
                sa.text("UPDATE companies SET rif = NULL WHERE id = :id"),
                {"id": row.id},
            )
        else:
            seen.add(rif)


def upgrade() -> None:
    bind = op.get_bind()
    _deduplicate_rifs(bind)

    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("companies")}
    if "ix_companies_rif" in indexes:
        op.drop_index("ix_companies_rif", table_name="companies")
    op.create_index("ix_companies_rif", "companies", ["rif"], unique=True)

    if bind.dialect.name != "mysql":
        return

    company_retention_fk = _foreign_key_name(bind, "company_retentions", "company_id")
    invoice_retention_fk = _foreign_key_name(bind, "invoice_retentions", "company_id")

    if company_retention_fk:
        op.drop_constraint(company_retention_fk, "company_retentions", type_="foreignkey")
    op.create_foreign_key(
        "fk_company_retentions_company_cascade",
        "company_retentions",
        "companies",
        ["company_id"],
        ["id"],
        ondelete="CASCADE",
    )

    if invoice_retention_fk:
        op.drop_constraint(invoice_retention_fk, "invoice_retentions", type_="foreignkey")
    op.create_foreign_key(
        "fk_invoice_retentions_company_set_null",
        "invoice_retentions",
        "companies",
        ["company_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    bind = op.get_bind()
    op.drop_index("ix_companies_rif", table_name="companies")
    op.create_index("ix_companies_rif", "companies", ["rif"], unique=False)

    if bind.dialect.name != "mysql":
        return

    company_retention_fk = _foreign_key_name(bind, "company_retentions", "company_id")
    invoice_retention_fk = _foreign_key_name(bind, "invoice_retentions", "company_id")
    if company_retention_fk:
        op.drop_constraint(company_retention_fk, "company_retentions", type_="foreignkey")
    op.create_foreign_key(
        "fk_company_retentions_company",
        "company_retentions",
        "companies",
        ["company_id"],
        ["id"],
    )
    if invoice_retention_fk:
        op.drop_constraint(invoice_retention_fk, "invoice_retentions", type_="foreignkey")
    op.create_foreign_key(
        "fk_invoice_retentions_company",
        "invoice_retentions",
        "companies",
        ["company_id"],
        ["id"],
    )
