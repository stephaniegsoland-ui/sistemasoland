import secrets
import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.api.endpoints.documents import ScannedDocument
from app.core.audit import add_audit_entry
from app.core.auth import current_active_user
from app.core.db import get_async_session
from app.core.notifications import broadcast_notification
from app.models.calendar import CalendarMeeting
from app.models.notification import Notification
from app.models.operations import OperationalTask, utc_now_naive
from app.models.procura import Procura
from app.models.user import User
from app.models.vehicle import Vehicle
from app.schemas.calendar import (
    CalendarEventRead,
    CalendarMeetingCreate,
    CalendarMeetingRead,
    CalendarMeetingStatusUpdate,
    CalendarParticipantRead,
)

router = APIRouter()
JITSI_BASE_URL = "https://meet.jit.si"


def _require_calendar_access(user: User) -> None:
    if user.level != 1 and user.permissions is not None and "agenda" not in user.permissions:
        raise HTTPException(status_code=403, detail="No tienes permiso para acceder al módulo de agenda.")


def _utc_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _meeting_read(meeting: CalendarMeeting, organizer: User) -> CalendarMeetingRead:
    return CalendarMeetingRead(
        id=meeting.id,
        title=meeting.title,
        description=meeting.description,
        starts_at=meeting.starts_at,
        ends_at=meeting.ends_at,
        organizer_id=meeting.organizer_id,
        organizer_name=organizer.nombre_completo or organizer.username,
        attendee_ids=meeting.attendee_ids,
        status=meeting.status,
        video_url=f"{JITSI_BASE_URL}/{meeting.room_name}",
    )


@router.get("/events", response_model=list[CalendarEventRead])
async def list_calendar_events(
    start: date = Query(...),
    end: date = Query(...),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    _require_calendar_access(user)
    if end < start or (end - start).days > 93:
        raise HTTPException(status_code=422, detail="El rango de agenda debe ser válido y no superar 93 días.")

    range_start = datetime.combine(start, time.min)
    range_end = datetime.combine(end + timedelta(days=1), time.min)
    events: list[CalendarEventRead] = []

    task_query = select(OperationalTask).where(
        OperationalTask.due_at >= range_start,
        OperationalTask.due_at < range_end,
    )
    if not (user.is_superuser or user.level <= 2):
        task_query = task_query.where(
            (OperationalTask.assignee_id == user.id)
            | (OperationalTask.created_by_id == user.id)
        )
    tasks = (await session.execute(task_query)).scalars().all()
    events.extend(
        CalendarEventRead(
            id=f"task:{task.id}",
            title=task.title,
            description=task.description,
            starts_at=task.due_at,
            event_type="task",
            status=task.status,
            source_url="/dashboard/tareas",
        )
        for task in tasks
    )

    documents = (
        await session.execute(
            select(ScannedDocument).where(
                ScannedDocument.expiration_date >= start,
                ScannedDocument.expiration_date <= end,
            )
        )
    ).scalars().all()
    events.extend(
        CalendarEventRead(
            id=f"document:{document.id}",
            title=f"Vence: {document.original_filename}",
            starts_at=datetime.combine(document.expiration_date, time.min),
            event_type="document",
            status="upcoming",
            source_url="/dashboard/documentos",
            all_day=True,
        )
        for document in documents
        if document.expiration_date is not None
    )

    procurement_query = select(Procura).where(
        Procura.requested_at >= range_start,
        Procura.requested_at < range_end,
        Procura.status.in_(("pending", "pending_supervisor", "pending_admin")),
    )
    if user.is_superuser or user.level <= 2:
        procuras = (await session.execute(procurement_query)).scalars().all()
    else:
        procurement_query = procurement_query.where(Procura.requester_id == user.id)
        procuras = (await session.execute(procurement_query)).scalars().all()
    events.extend(
        CalendarEventRead(
            id=f"procurement:{procura.id}",
            title=f"Procura pendiente: {procura.reference or str(procura.id)[:8]}",
            description=procura.description,
            starts_at=procura.requested_at,
            event_type="procurement",
            status=procura.status,
            source_url="/dashboard/procura",
        )
        for procura in procuras
    )

    meetings = (
        await session.execute(
            select(CalendarMeeting).where(
                CalendarMeeting.starts_at < range_end,
                CalendarMeeting.ends_at >= range_start,
            )
        )
    ).scalars().all()
    for meeting in meetings:
        if meeting.status == "cancelled":
            continue
        if (
            user.id != meeting.organizer_id
            and str(user.id) not in meeting.attendee_ids
            and not (user.is_superuser or user.level <= 2)
        ):
            continue
        events.append(
            CalendarEventRead(
                id=f"meeting:{meeting.id}",
                title=meeting.title,
                description=meeting.description,
                starts_at=meeting.starts_at,
                ends_at=meeting.ends_at,
                event_type="meeting",
                status=meeting.status,
                source_url="/dashboard/agenda",
                video_url=f"{JITSI_BASE_URL}/{meeting.room_name}",
            )
        )

    vehicles = (
        await session.execute(select(Vehicle).where(Vehicle.service_interval_km.is_not(None)))
    ).scalars().all()
    today = utc_now_naive().date()
    if start <= today <= end:
        for vehicle in vehicles:
            if (
                vehicle.service_interval_km
                and vehicle.last_service_km is not None
                and vehicle.km_actual >= vehicle.last_service_km + vehicle.service_interval_km
            ):
                events.append(
                    CalendarEventRead(
                        id=f"maintenance:{vehicle.id}",
                        title=f"Mantenimiento vencido: {vehicle.license_plate}",
                        description=f"{vehicle.model} alcanzó el intervalo de servicio por kilometraje.",
                        starts_at=datetime.combine(today, time.min),
                        event_type="maintenance",
                        status="overdue",
                        source_url="/dashboard/vehiculos",
                        all_day=True,
                    )
                )

    return sorted(events, key=lambda event: event.starts_at)


@router.get("/participants", response_model=list[CalendarParticipantRead])
async def list_calendar_participants(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    _require_calendar_access(user)
    participants = (
        await session.execute(
            select(User).where(User.is_active.is_(True)).order_by(User.username)
        )
    ).scalars().all()
    return [
        CalendarParticipantRead(id=participant.id, name=participant.nombre_completo or participant.username)
        for participant in participants
    ]


@router.get("/meetings", response_model=list[CalendarMeetingRead])
async def list_calendar_meetings(
    start: datetime = Query(...),
    end: datetime = Query(...),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    _require_calendar_access(user)
    start_at = _utc_naive(start)
    end_at = _utc_naive(end)
    if end_at <= start_at or end_at - start_at > timedelta(days=93):
        raise HTTPException(status_code=422, detail="El rango de reuniones no es válido.")
    query = select(CalendarMeeting).where(
        CalendarMeeting.starts_at < end_at,
        CalendarMeeting.ends_at >= start_at,
    )
    meetings = (await session.execute(query.order_by(CalendarMeeting.starts_at))).scalars().all()
    if not (user.is_superuser or user.level <= 2):
        meetings = [
            meeting for meeting in meetings
            if meeting.organizer_id == user.id or str(user.id) in meeting.attendee_ids
        ]
    organizer_ids = {meeting.organizer_id for meeting in meetings}
    organizers = (
        await session.execute(select(User).where(User.id.in_(organizer_ids)))
    ).scalars().all() if organizer_ids else []
    organizer_by_id = {organizer.id: organizer for organizer in organizers}
    return [
        _meeting_read(meeting, organizer_by_id[meeting.organizer_id])
        for meeting in meetings
        if meeting.organizer_id in organizer_by_id
    ]


@router.post("/meetings", response_model=CalendarMeetingRead, status_code=status.HTTP_201_CREATED)
async def create_calendar_meeting(
    meeting_in: CalendarMeetingCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    _require_calendar_access(user)
    starts_at = _utc_naive(meeting_in.starts_at)
    ends_at = _utc_naive(meeting_in.ends_at)
    if starts_at <= utc_now_naive():
        raise HTTPException(status_code=422, detail="La reunión debe programarse para una fecha futura.")

    attendee_ids = list(dict.fromkeys(meeting_in.attendee_ids))
    if user.id in attendee_ids:
        attendee_ids.remove(user.id)
    users = (
        await session.execute(select(User).where(User.id.in_(attendee_ids), User.is_active.is_(True)))
    ).scalars().all() if attendee_ids else []
    if len(users) != len(attendee_ids):
        raise HTTPException(status_code=404, detail="Uno o más participantes no existen o están inactivos.")

    meeting = CalendarMeeting(
        title=meeting_in.title.strip(),
        description=meeting_in.description,
        starts_at=starts_at,
        ends_at=ends_at,
        organizer_id=user.id,
        attendee_ids=[str(attendee_id) for attendee_id in attendee_ids],
        room_name=f"soland-{secrets.token_urlsafe(24)}",
    )
    session.add(meeting)
    add_audit_entry(
        session,
        actor=user,
        action="calendar.meeting_created",
        entity_type="calendar_meeting",
        entity_id=str(meeting.id),
        details={"attendee_count": len(attendee_ids)},
    )
    notifications: list[tuple[Notification, uuid.UUID]] = []
    for attendee in users:
        notification = Notification(
            user_id=str(attendee.id),
            title="Nueva videollamada programada",
            message=f"{user.username} te invitó a: {meeting.title}"[:255],
            type="calendar_meeting",
            payload=f"calendar-meeting|{meeting.id}",
        )
        session.add(notification)
        notifications.append((notification, attendee.id))
    await session.commit()
    await session.refresh(meeting)
    for notification, attendee_id in notifications:
        await session.refresh(notification)
        broadcast_notification(
            attendee_id,
            {
                "id": notification.id,
                "user_id": notification.user_id,
                "title": notification.title,
                "message": notification.message,
                "type": notification.type,
                "payload": notification.payload,
                "read": notification.is_read,
                "created_at": notification.created_at.isoformat(),
            },
        )
    return _meeting_read(meeting, user)


@router.patch("/meetings/{meeting_id}", response_model=CalendarMeetingRead)
async def update_calendar_meeting(
    meeting_id: uuid.UUID,
    update_in: CalendarMeetingStatusUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    _require_calendar_access(user)
    meeting = await session.get(CalendarMeeting, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="Reunión no encontrada.")
    if meeting.organizer_id != user.id and not (user.is_superuser or user.level <= 2):
        raise HTTPException(status_code=403, detail="Solo quien organiza o supervisa puede cancelar esta reunión.")
    if meeting.status == "cancelled":
        raise HTTPException(status_code=409, detail="La reunión ya está cancelada.")

    meeting.status = update_in.status
    session.add(meeting)
    add_audit_entry(
        session,
        actor=user,
        action="calendar.meeting_cancelled",
        entity_type="calendar_meeting",
        entity_id=str(meeting.id),
    )
    attendee_ids = [uuid.UUID(attendee_id) for attendee_id in meeting.attendee_ids]
    attendees = (
        await session.execute(select(User).where(User.id.in_(attendee_ids)))
    ).scalars().all() if attendee_ids else []
    notifications: list[tuple[Notification, uuid.UUID]] = []
    for attendee in attendees:
        notification = Notification(
            user_id=str(attendee.id),
            title="Videollamada cancelada",
            message=f"La reunión '{meeting.title}' fue cancelada por {user.username}."[:255],
            type="calendar_meeting",
            payload=f"calendar-meeting|{meeting.id}",
        )
        session.add(notification)
        notifications.append((notification, attendee.id))
    await session.commit()
    organizer = await session.get(User, meeting.organizer_id)
    if organizer is None:
        raise HTTPException(status_code=404, detail="Organizador no encontrado.")
    for notification, attendee_id in notifications:
        await session.refresh(notification)
        broadcast_notification(
            attendee_id,
            {
                "id": notification.id,
                "user_id": notification.user_id,
                "title": notification.title,
                "message": notification.message,
                "type": notification.type,
                "payload": notification.payload,
                "read": notification.is_read,
                "created_at": notification.created_at.isoformat(),
            },
        )
    return _meeting_read(meeting, organizer)
