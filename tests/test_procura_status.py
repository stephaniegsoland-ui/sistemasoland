import uuid
import unittest

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import select

from app.api.endpoints.procura import update_procura
from app.models.notification import Notification
from app.models.operations import ProcuraStatusEvent
from app.models.procura import Procura
from app.models.user import User
from app.schemas.procura import ProcuraUpdate


class ProcuraStatusTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Procura.__table__.create)
            await connection.run_sync(Notification.__table__.create)
            await connection.run_sync(ProcuraStatusEvent.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_procura_requires_supervisor_then_admin_approval(self):
        requester_id = uuid.uuid4()
        supervisor = User(id=uuid.uuid4(), level=2)
        admin = User(id=uuid.uuid4(), level=1)

        async with self.session_factory() as session:
            procura = Procura(
                requester_id=requester_id,
                requester_name="requester",
                status="pending",
                items=[],
                attribute={},
            )
            session.add(procura)
            await session.commit()

            sent_to_admin = await update_procura(
                procura.id,
                ProcuraUpdate(status="pending_admin"),
                session,
                supervisor,
            )
            sent_to_admin_status = sent_to_admin.status
            updated_procura = await update_procura(
                procura.id,
                ProcuraUpdate(status="approved"),
                session,
                admin,
            )

            notifications = (await session.execute(select(Notification))).scalars().all()
            status_events = (
                await session.execute(select(ProcuraStatusEvent).order_by(ProcuraStatusEvent.changed_at))
            ).scalars().all()

        self.assertEqual(sent_to_admin_status, "pending_admin")
        self.assertEqual(updated_procura.status, "approved")
        self.assertEqual(len(notifications), 2)
        self.assertTrue(all(notification.user_id == str(requester_id) for notification in notifications))
        self.assertEqual(
            [event.to_status for event in status_events],
            ["pending_admin", "approved"],
        )

    async def test_admin_cannot_skip_supervisor_approval(self):
        admin = User(id=uuid.uuid4(), level=1)
        async with self.session_factory() as session:
            procura = Procura(status="pending_supervisor", items=[], attribute={})
            session.add(procura)
            await session.commit()
            with self.assertRaises(HTTPException) as context:
                await update_procura(
                    procura.id,
                    ProcuraUpdate(status="approved"),
                    session,
                    admin,
                )
        self.assertEqual(getattr(context.exception, "status_code", None), 403)


if __name__ == "__main__":
    unittest.main()
