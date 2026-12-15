import asyncio
import os
import subprocess
import sys

from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine


async def prepare_legacy_schema() -> None:
    engine = create_async_engine(os.environ["DB_URL"])
    async with engine.begin() as connection:
        await connection.exec_driver_sql("SET FOREIGN_KEY_CHECKS = 0")
        for table in (
            "peajes",
            "invoice_retentions",
            "company_retentions",
            "companies",
            "alembic_version",
        ):
            await connection.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")
        await connection.exec_driver_sql("SET FOREIGN_KEY_CHECKS = 1")

        await connection.exec_driver_sql(
            """
            CREATE TABLE companies (
                id CHAR(32) NOT NULL PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                rif VARCHAR(255) NULL,
                address TEXT NULL,
                phone VARCHAR(255) NULL,
                email VARCHAR(255) NULL,
                contact_name VARCHAR(255) NULL,
                status VARCHAR(255) NOT NULL,
                default_retention_percent FLOAT NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                INDEX ix_companies_rif (rif)
            )
            """
        )
        await connection.exec_driver_sql(
            """
            CREATE TABLE company_retentions (
                id CHAR(32) NOT NULL PRIMARY KEY,
                company_id CHAR(32) NOT NULL,
                description VARCHAR(255) NOT NULL,
                amount FLOAT NOT NULL,
                percent FLOAT NOT NULL,
                status VARCHAR(255) NOT NULL,
                due_date DATE NULL,
                created_at DATETIME NOT NULL,
                CONSTRAINT fk_company_retentions_company
                    FOREIGN KEY (company_id) REFERENCES companies(id)
            )
            """
        )
        await connection.exec_driver_sql(
            """
            CREATE TABLE invoice_retentions (
                id CHAR(32) NOT NULL PRIMARY KEY,
                company_id CHAR(32) NULL,
                supplier_name VARCHAR(255) NULL,
                supplier_address VARCHAR(255) NULL,
                rif VARCHAR(255) NULL,
                total_amount FLOAT NOT NULL,
                taxable_base FLOAT NOT NULL,
                iva_amount FLOAT NOT NULL,
                retention_amount FLOAT NOT NULL,
                retention_percent FLOAT NOT NULL,
                retention_status VARCHAR(255) NOT NULL,
                collected BOOLEAN NOT NULL,
                image_url VARCHAR(255) NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                CONSTRAINT fk_invoice_retentions_company
                    FOREIGN KEY (company_id) REFERENCES companies(id)
            )
            """
        )
        await connection.exec_driver_sql(
            """
            INSERT INTO companies
                (id, name, rif, status, default_retention_percent, created_at, updated_at)
            VALUES
                ('00000000000000000000000000000001', 'Primera', 'J-1', 'activo', 0,
                 '2026-01-01', '2026-01-01'),
                ('00000000000000000000000000000002', 'Segunda', 'J-1', 'activo', 0,
                 '2026-01-02', '2026-01-02')
            """
        )
    await engine.dispose()


async def verify_migration() -> None:
    engine = create_async_engine(os.environ["DB_URL"])
    async with engine.connect() as connection:
        indexes = await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_indexes("companies")
        )
        rif_index = next(index for index in indexes if index["name"] == "ix_companies_rif")
        assert rif_index["unique"] is True

        company_fk = await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_foreign_keys(
                "company_retentions"
            )
        )
        invoice_fk = await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_foreign_keys(
                "invoice_retentions"
            )
        )
        assert company_fk[0]["options"]["ondelete"] == "CASCADE"
        assert invoice_fk[0]["options"]["ondelete"] == "SET NULL"

        rows = await connection.exec_driver_sql(
            "SELECT id, rif FROM companies ORDER BY id"
        )
        assert rows.all() == [
            ("00000000000000000000000000000001", "J-1"),
            ("00000000000000000000000000000002", None),
        ]
        peajes = await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_columns("peajes")
        )
        assert "driver" in {column["name"] for column in peajes}
    await engine.dispose()


def main() -> None:
    asyncio.run(prepare_legacy_schema())
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        check=True,
    )
    asyncio.run(verify_migration())
    print("company migration MySQL test passed")


if __name__ == "__main__":
    main()
