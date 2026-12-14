import asyncio
import unittest
import uuid

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.endpoints.companies import create_company, delete_company
from app.main import app
from app.models.company import Company, CompanyRetention, InvoiceRetention
from app.schemas.company import CompanyCreate


class CompanyApiTests(unittest.TestCase):
    def test_companies_endpoint_is_available(self):
        client = TestClient(app)
        response = client.get('/api/admin/companies')
        self.assertIn(response.status_code, (200, 401))

    def test_admin_overview_endpoint_returns_summary(self):
        client = TestClient(app)
        response = client.get('/api/admin/overview')
        self.assertIn(response.status_code, (200, 401))
        if response.status_code == 200:
            payload = response.json()
            self.assertIn('total_retentions_month', payload)
            self.assertIn('pending_amount', payload)
            self.assertIn('companies_count', payload)
            self.assertIn('retentions_last_7', payload)

    def test_company_deletion_cascades_retentions_and_unlinks_invoices(self):
        async def scenario():
            engine = create_async_engine("sqlite+aiosqlite://")
            async with engine.begin() as connection:
                await connection.run_sync(
                    lambda sync_connection: SQLModel.metadata.create_all(
                        sync_connection,
                        tables=[
                            Company.__table__,
                            CompanyRetention.__table__,
                            InvoiceRetention.__table__,
                        ],
                    )
                )

            session_factory = sessionmaker(
                engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )
            async with session_factory() as session:
                company = Company(name="Empresa prueba", rif="J-123")
                session.add(company)
                await session.commit()
                await session.refresh(company)

                session.add(CompanyRetention(
                    company_id=company.id,
                    description="Retención prueba",
                ))
                session.add(InvoiceRetention(
                    company_id=company.id,
                    supplier_name="Proveedor prueba",
                ))
                await session.commit()

                await delete_company(company.id, session, None)
                await session.commit()

                company_result = await session.exec(
                    select(Company).where(Company.id == company.id)
                )
                retention_result = await session.exec(
                    select(CompanyRetention).where(
                        CompanyRetention.company_id == company.id
                    )
                )
                invoice_result = await session.exec(select(InvoiceRetention))

                self.assertIsNone(company_result.first())
                self.assertIsNone(retention_result.first())
                invoice = invoice_result.first()
                self.assertIsNotNone(invoice)
                self.assertIsNone(invoice.company_id)

            await engine.dispose()

        asyncio.run(scenario())

    def test_duplicate_rif_is_rejected(self):
        async def scenario():
            engine = create_async_engine("sqlite+aiosqlite://")
            async with engine.begin() as connection:
                await connection.run_sync(
                    lambda sync_connection: SQLModel.metadata.create_all(
                        sync_connection,
                        tables=[Company.__table__],
                    )
                )

            session_factory = sessionmaker(
                engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )
            async with session_factory() as session:
                first = Company(name="Primera", rif="J-999")
                session.add(first)
                await session.commit()

                duplicate = CompanyCreate(name="Segunda", rif="J-999")
                with self.assertRaisesRegex(Exception, "Ya existe"):
                    await create_company(duplicate, session, None)

            await engine.dispose()

        asyncio.run(scenario())

    def test_health_response_includes_request_id(self):
        client = TestClient(app)
        request_id = uuid.uuid4().hex
        response = client.get("/health", headers={"X-Request-ID": request_id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-Request-ID"], request_id)


if __name__ == '__main__':
    unittest.main()
