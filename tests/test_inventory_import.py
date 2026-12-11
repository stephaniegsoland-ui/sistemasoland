import unittest
import uuid

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.endpoints.inventary import import_inventory_items
from app.models.inventory import Category, ItemInventary
from app.schemas.inventary import InventoryImportItem, InventoryImportRequest
from app.models.user import User


class InventoryImportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Category.__table__.create)
            await connection.run_sync(ItemInventary.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_import_preserves_existing_minimum_when_csv_omits_it(self):
        async with self.session_factory() as session:
            category = Category(name="Herramientas")
            session.add(category)
            await session.commit()
            await session.refresh(category)
            existing = ItemInventary(
                name="Taladro",
                quantity=2,
                minimum_quantity=8,
                category_id=category.id,
            )
            session.add(existing)
            await session.commit()

            imported = await import_inventory_items(
                InventoryImportRequest(
                    category_id=category.id,
                    items=[
                        InventoryImportItem(name="Taladro", quantity=4),
                        InventoryImportItem(name="Llave", quantity=1),
                    ],
                ),
                session,
                User(id=uuid.uuid4(), level=1),
            )

        self.assertEqual(len(imported), 2)
        self.assertEqual(existing.quantity, 4)
        self.assertEqual(existing.minimum_quantity, 8)
        self.assertEqual(imported[1].minimum_quantity, 5)

    async def test_import_rejects_duplicate_names_case_insensitively(self):
        async with self.session_factory() as session:
            category = Category(name="Repuestos")
            session.add(category)
            await session.commit()
            await session.refresh(category)
            request = InventoryImportRequest(
                category_id=category.id,
                items=[
                    InventoryImportItem(name="Filtro", quantity=1),
                    InventoryImportItem(name=" filtro ", quantity=2),
                ],
            )

            with self.assertRaises(HTTPException) as context:
                await import_inventory_items(
                    request,
                    session,
                    User(id=uuid.uuid4(), level=1),
                )

        self.assertEqual(context.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
