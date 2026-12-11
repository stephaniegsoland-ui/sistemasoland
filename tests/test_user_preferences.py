import uuid
import unittest

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.endpoints.settings import UserPreferences, get_preferences, save_preferences
from app.models.settings import AuditLog
from app.models.user import User


class UserThemePreferenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(User.__table__.create)
            await connection.run_sync(AuditLog.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_theme_is_persisted_per_user_and_defaults_for_existing_preferences(self):
        user = User(
            id=uuid.uuid4(),
            username="theme-user",
            email="theme@example.com",
            hashed_password="test-hash",
            settings={"preferences": {"language": "es-VE"}},
        )
        async with self.session_factory() as session:
            session.add(user)
            await session.commit()

            existing = await get_preferences(user)
            selected = UserPreferences(seasonal_theme="christmas")
            saved = await save_preferences(selected, session, user)
            persisted = await get_preferences(await session.get(User, user.id))

        self.assertEqual(existing.seasonal_theme, "classic")
        self.assertEqual(saved.seasonal_theme, "christmas")
        self.assertEqual(persisted.seasonal_theme, "christmas")
        with self.assertRaises(ValueError):
            UserPreferences(seasonal_theme="unknown")


if __name__ == "__main__":
    unittest.main()
