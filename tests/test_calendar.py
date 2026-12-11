import uuid
import unittest
from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import select

from app.api.endpoints.calendar import (
    create_calendar_meeting,
    list_calendar_events,
    list_calendar_meetings,
    update_calendar_meeting,
)
from app.api.endpoints.documents import ScannedDocument
from app.models.calendar import CalendarMeeting
from app.models.notification import Notification
from app.models.operations import OperationalTask
from app.models.procura import Procura
from app.models.settings import AuditLog
from app.models.user import User
from app.models.vehicle import Vehicle
from app.schemas.calendar import CalendarMeetingCreate, CalendarMeetingStatusUpdate


def make_user(level: int = 3) -> User:
    suffix = uuid.uuid4().hex[:8]
    return User(
        id=uuid.uuid4(),
        username=f"calendar_{suffix}",
        email=f"{suffix}@example.com",
        hashed_password="test-hash",
        level=level,
        is_active=True,
    )


class CalendarTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            for model in (
                User,
                CalendarMeeting,
                Notification,
                AuditLog,
                OperationalTask,
                ScannedDocument,
                Procura,
                Vehicle,
            ):
                await connection.run_sync(model.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_meeting_room_is_random_and_only_visible_to_invitees_or_managers(self):
        organizer = make_user()
        attendee = make_user()
        outsider = make_user()
        start = datetime.now(timezone.utc) + timedelta(days=2)
        meeting_input = CalendarMeetingCreate(
            title="Revisión semanal",
            starts_at=start,
            ends_at=start + timedelta(minutes=45),
            attendee_ids=[attendee.id],
        )
        async with self.session_factory() as session:
            session.add_all([organizer, attendee, outsider])
            await session.commit()
            with patch("app.api.endpoints.calendar.broadcast_notification"):
                meeting = await create_calendar_meeting(meeting_input, session, organizer)
            self.assertTrue(meeting.video_url.startswith("https://meet.jit.si/soland-"))
            room_name = meeting.video_url.rsplit("/", 1)[-1]
            self.assertGreaterEqual(len(room_name.removeprefix("soland-")), 32)
            self.assertEqual(len((await session.execute(select(AuditLog))).scalars().all()), 1)

            listing_start = start - timedelta(hours=1)
            listing_end = start + timedelta(hours=1)
            attendee_meetings = await list_calendar_meetings(listing_start, listing_end, session, attendee)
            outsider_meetings = await list_calendar_meetings(listing_start, listing_end, session, outsider)
            admin_meetings = await list_calendar_meetings(listing_start, listing_end, session, make_user(1))

            self.assertEqual([item.id for item in attendee_meetings], [meeting.id])
            self.assertEqual(outsider_meetings, [])
            self.assertEqual([item.id for item in admin_meetings], [meeting.id])

    async def test_calendar_collects_visible_task_document_and_pending_procurement(self):
        user = make_user()
        tomorrow = date.today() + timedelta(days=1)
        task = OperationalTask(
            title="Revisar equipo",
            created_by_id=user.id,
            assignee_id=user.id,
            due_at=datetime.combine(tomorrow, time(hour=11)),
        )
        document = ScannedDocument(
            uploaded_by=user.id,
            original_filename="licencia.pdf",
            stored_filename="licencia-stored.pdf",
            expiration_date=tomorrow,
        )
        procurement = Procura(
            requester_id=user.id,
            reference=f"REQ-{uuid.uuid4().hex[:6]}",
            status="pending_supervisor",
            requested_at=datetime.combine(tomorrow, time(hour=9)),
        )
        async with self.session_factory() as session:
            session.add_all([user, task, document, procurement])
            await session.commit()
            events = await list_calendar_events(tomorrow, tomorrow, session, user)

        self.assertEqual({event.event_type for event in events}, {"task", "document", "procurement"})
        self.assertEqual(len(events), 3)

    async def test_meeting_can_only_be_cancelled_by_organizer_or_manager(self):
        organizer = make_user()
        attendee = make_user()
        start = datetime.now(timezone.utc) + timedelta(days=1)
        async with self.session_factory() as session:
            session.add_all([organizer, attendee])
            await session.commit()
            meeting = await create_calendar_meeting(
                CalendarMeetingCreate(
                    title="Revisión de proyecto",
                    starts_at=start,
                    ends_at=start + timedelta(minutes=30),
                    attendee_ids=[attendee.id],
                ),
                session,
                organizer,
            )
            with self.assertRaises(HTTPException) as denied:
                await update_calendar_meeting(
                    meeting.id,
                    CalendarMeetingStatusUpdate(status="cancelled"),
                    session,
                    attendee,
                )
            with patch("app.api.endpoints.calendar.broadcast_notification"):
                cancelled = await update_calendar_meeting(
                    meeting.id,
                    CalendarMeetingStatusUpdate(status="cancelled"),
                    session,
                    organizer,
                )
            notifications = (await session.execute(select(Notification))).scalars().all()

        self.assertEqual(denied.exception.status_code, 403)
        self.assertEqual(cancelled.status, "cancelled")
        self.assertEqual(len(notifications), 2)

    async def test_calendar_requires_module_permission(self):
        user = make_user()
        user.permissions = []
        async with self.session_factory() as session:
            with self.assertRaises(HTTPException) as context:
                await list_calendar_events(date.today(), date.today(), session, user)

        self.assertEqual(context.exception.status_code, 403)
