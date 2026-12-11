import uuid
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.auth import current_active_user, get_supervisor_or_admin
from app.core.audit import add_audit_entry
from app.core.db import engine, get_async_session
from app.core.notifications import broadcast_notification
from app.models.company import Company
from app.models.inventory import ItemInventary
from app.models.notification import Notification
from app.models.operations import OperationalTask, ProcuraStatusEvent, utc_now_naive
from app.models.operations import ProcuraPurchaseOrder, SupplierQuote
from app.models.procura import Procura
from app.models.user import User
from app.models.vehicle import Vehicle
from app.schemas.operations import (
    OperationalTaskCreate,
    OperationalTaskBulkStatusUpdate,
    OperationalTaskRead,
    OperationalTaskUpdate,
    PurchaseOrderCreate,
    PurchaseOrderRead,
    SupplierQuoteCreate,
    SupplierQuoteRead,
)

router = APIRouter()
logger = logging.getLogger("soland.operations")


def _can_manage_tasks(user: User) -> bool:
    return bool(user.is_superuser or user.level <= 2)


def _require_task_access(user: User) -> None:
    if user.level != 1 and user.permissions is not None and "tareas" not in user.permissions:
        raise HTTPException(status_code=403, detail="No tienes permiso para acceder al módulo de tareas.")


def _to_utc_naive(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


@router.get("/tasks", response_model=list[OperationalTaskRead])
async def list_operational_tasks(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    _require_task_access(user)
    query = select(OperationalTask)
    if not _can_manage_tasks(user):
        query = query.where(
            (OperationalTask.assignee_id == user.id)
            | (OperationalTask.created_by_id == user.id)
        )
    if status_filter:
        if status_filter not in {"open", "in_progress", "completed", "cancelled"}:
            raise HTTPException(status_code=422, detail="Estado de tarea no válido.")
        query = query.where(OperationalTask.status == status_filter)
    query = query.order_by(OperationalTask.due_at.asc(), OperationalTask.created_at.desc())
    return (await session.execute(query)).scalars().all()


@router.post(
    "/tasks",
    response_model=OperationalTaskRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_operational_task(
    task_in: OperationalTaskCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    _require_task_access(user)
    assignee_id = task_in.assignee_id
    if not _can_manage_tasks(user):
        if assignee_id not in {None, user.id}:
            raise HTTPException(status_code=403, detail="Solo un supervisor puede asignar tareas a otros usuarios.")
        assignee_id = user.id

    if not task_in.title.strip():
        raise HTTPException(status_code=422, detail="El título de la tarea no puede estar vacío.")
    assignee = await session.get(User, assignee_id) if assignee_id else None
    if assignee_id and (assignee is None or not assignee.is_active):
        raise HTTPException(status_code=404, detail="El responsable no existe o está inactivo.")

    now = utc_now_naive()
    task = OperationalTask(
        title=task_in.title.strip(),
        description=task_in.description,
        priority=task_in.priority,
        status="open",
        created_by_id=user.id,
        assignee_id=assignee_id,
        due_at=_to_utc_naive(task_in.due_at),
        created_at=now,
        updated_at=now,
        related_module=task_in.related_module,
        related_id=task_in.related_id,
    )
    session.add(task)
    add_audit_entry(
        session,
        actor=user,
        action="task.created",
        entity_type="operational_task",
        entity_id=str(task.id),
        details={"assignee_id": str(assignee_id) if assignee_id else None, "priority": task.priority},
    )
    if assignee and assignee.id != user.id:
        notification = Notification(
            user_id=str(assignee.id),
            title="Nueva tarea asignada",
            message=f"{user.username} te asignó: {task.title}"[:255],
            type="task",
            payload=f"task|{task.id}",
        )
        session.add(notification)
    await session.commit()
    await session.refresh(task)
    if assignee and assignee.id != user.id:
        await session.refresh(notification)
        broadcast_notification(
            assignee.id,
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
    return task


@router.patch("/tasks/{task_id}", response_model=OperationalTaskRead)
async def update_operational_task(
    task_id: uuid.UUID,
    task_in: OperationalTaskUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    _require_task_access(user)
    task = await session.get(OperationalTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Tarea no encontrada.")
    can_manage = _can_manage_tasks(user)
    if not can_manage and task.assignee_id != user.id:
        raise HTTPException(status_code=403, detail="No tienes permiso para modificar esta tarea.")

    update_data = task_in.model_dump(exclude_unset=True)
    if not can_manage and set(update_data) - {"status"}:
        raise HTTPException(status_code=403, detail="Solo un supervisor puede editar los datos de una tarea.")
    assignee_id = update_data.get("assignee_id")
    if "title" in update_data and update_data["title"] is not None and not update_data["title"].strip():
        raise HTTPException(status_code=422, detail="El título de la tarea no puede estar vacío.")
    if can_manage and assignee_id:
        assignee = await session.get(User, assignee_id)
        if assignee is None or not assignee.is_active:
            raise HTTPException(status_code=404, detail="El responsable no existe o está inactivo.")

    for field in ("title", "description", "priority", "assignee_id", "due_at"):
        if field in update_data:
            value = update_data[field]
            if field == "title" and value is not None:
                value = value.strip()
            elif field == "due_at":
                value = _to_utc_naive(value)
            setattr(task, field, value)

    next_status = update_data.get("status")
    if next_status is not None:
        task.status = next_status
        task.completed_at = utc_now_naive() if next_status == "completed" else None
        if next_status in {"open", "in_progress"}:
            task.escalated_at = None

    if "due_at" in update_data:
        task.escalated_at = None
    task.updated_at = utc_now_naive()
    add_audit_entry(
        session,
        actor=user,
        action="task.updated",
        entity_type="operational_task",
        entity_id=str(task.id),
        details={"fields": sorted(update_data.keys())},
    )
    session.add(task)
    await session.commit()
    await session.refresh(task)
    return task


@router.post("/tasks/bulk-status", response_model=list[OperationalTaskRead])
async def bulk_update_task_status(
    payload: OperationalTaskBulkStatusUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    _require_task_access(user)
    if not _can_manage_tasks(user):
        raise HTTPException(status_code=403, detail="Solo un supervisor puede actualizar tareas en bloque.")
    task_ids = list(dict.fromkeys(payload.task_ids))
    result = await session.execute(
        select(OperationalTask).where(OperationalTask.id.in_(task_ids))
    )
    tasks = result.scalars().all()
    if len(tasks) != len(task_ids):
        raise HTTPException(status_code=404, detail="Una o más tareas no fueron encontradas.")
    if any(task.status not in {"open", "in_progress"} for task in tasks):
        raise HTTPException(status_code=409, detail="Las acciones en bloque solo aplican a tareas abiertas o en progreso.")

    now = utc_now_naive()
    for task in tasks:
        task.status = payload.status
        task.completed_at = now if payload.status == "completed" else None
        if payload.status == "in_progress":
            task.escalated_at = None
        task.updated_at = now
        session.add(task)

    add_audit_entry(
        session,
        actor=user,
        action="task.bulk_status_updated",
        entity_type="operational_task",
        details={"count": len(tasks), "status": payload.status, "task_ids": [str(task.id) for task in tasks]},
    )
    await session.commit()
    for task in tasks:
        await session.refresh(task)
    return tasks


@router.get("/operations/kpis")
async def get_operations_kpis(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    now = utc_now_naive()
    task_query = select(OperationalTask)
    if not _can_manage_tasks(user):
        task_query = task_query.where(
            (OperationalTask.assignee_id == user.id)
            | (OperationalTask.created_by_id == user.id)
        )
    tasks = (await session.execute(task_query)).scalars().all()
    open_tasks = [task for task in tasks if task.status in {"open", "in_progress"}]

    inventory = (
        await session.execute(
            select(ItemInventary.quantity, ItemInventary.minimum_quantity)
        )
    ).all()
    low_stock = sum(
        1
        for quantity, minimum in inventory
        if int(quantity or 0) <= int(minimum if minimum is not None else 5)
    )
    out_of_stock = sum(1 for quantity, _ in inventory if int(quantity or 0) <= 0)

    vehicle_statuses = (await session.execute(select(Vehicle.status))).scalars().all()
    available_vehicles = sum(
        1 for vehicle_status in vehicle_statuses
        if str(vehicle_status or "").strip().lower() in {"activo", "available", "disponible"}
    )
    pending_status = "pending_supervisor" if user.level == 2 else "pending_admin"
    pending_approvals = 0
    if user.level <= 2:
        pending_approvals = len(
            (
                await session.execute(
                    select(Procura.id).where(Procura.status == pending_status)
                )
            ).scalars().all()
        )

    approval_rows = (
        await session.execute(
            select(Procura.requested_at, ProcuraStatusEvent.changed_at)
            .join(ProcuraStatusEvent, ProcuraStatusEvent.procura_id == Procura.id)
            .where(
                ProcuraStatusEvent.to_status == "approved",
                ProcuraStatusEvent.changed_at >= now - timedelta(days=30),
            )
        )
    ).all()
    approval_hours = [
        max(0.0, (approved_at - requested_at).total_seconds() / 3600)
        for requested_at, approved_at in approval_rows
    ]

    return {
        "open_tasks": len(open_tasks),
        "overdue_tasks": sum(1 for task in open_tasks if task.due_at and task.due_at < now),
        "escalated_tasks": sum(1 for task in open_tasks if task.escalated_at is not None),
        "low_stock_items": low_stock,
        "out_of_stock_items": out_of_stock,
        "available_vehicles": available_vehicles,
        "total_vehicles": len(vehicle_statuses),
        "pending_approvals": pending_approvals,
        "average_approval_hours_30d": (
            round(sum(approval_hours) / len(approval_hours), 1)
            if approval_hours else None
        ),
    }


async def escalate_overdue_tasks() -> int:
    now = utc_now_naive()
    cutoff = now - timedelta(days=1)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        supervisors = (
            await session.execute(
                select(User).where(User.is_active.is_(True), User.level == 2)
            )
        ).scalars().all()
        if not supervisors:
            supervisors = (
                await session.execute(
                    select(User).where(
                        User.is_active.is_(True),
                        (User.level == 1) | User.is_superuser.is_(True),
                    )
                )
            ).scalars().all()
        recipients = [
            user for user in supervisors
            if (user.settings or {}).get("preferences", {}).get("notifications_enabled", True)
        ]
        if not recipients:
            return 0

        due_tasks = (
            await session.execute(
                select(OperationalTask).where(
                    OperationalTask.status.in_(("open", "in_progress")),
                    OperationalTask.due_at <= cutoff,
                    OperationalTask.escalated_at.is_(None),
                )
            )
        ).scalars().all()
        escalated_count = 0
        for task in due_tasks:
            claim = await session.execute(
                update(OperationalTask)
                .where(
                    OperationalTask.id == task.id,
                    OperationalTask.escalated_at.is_(None),
                    OperationalTask.status.in_(("open", "in_progress")),
                )
                .values(escalated_at=now, updated_at=now)
            )
            if claim.rowcount != 1:
                continue
            for recipient in recipients:
                session.add(
                    Notification(
                        user_id=str(recipient.id),
                        title="Tarea vencida escalada",
                        message=f"La tarea '{task.title}' lleva más de 24 horas vencida."[:255],
                        type="task_escalation",
                        payload=f"task-overdue|{task.id}",
                    )
                )
            escalated_count += 1

        if escalated_count == 0:
            return 0
        await session.commit()
        for recipient in recipients:
            for task in due_tasks:
                await session.refresh(task)
                if task.escalated_at == now:
                    broadcast_notification(
                        recipient.id,
                        {
                            "title": "Tarea vencida escalada",
                            "message": f"La tarea '{task.title}' lleva más de 24 horas vencida.",
                            "type": "task_escalation",
                            "payload": f"task-overdue|{task.id}",
                        },
                    )
        return escalated_count


async def remind_tasks_due_soon() -> int:
        now = utc_now_naive()
        deadline = now + timedelta(hours=24)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            tasks = (
                await session.execute(
                    select(OperationalTask).where(
                        OperationalTask.status.in_(("open", "in_progress")),
                        OperationalTask.assignee_id.is_not(None),
                        OperationalTask.due_at > now,
                        OperationalTask.due_at <= deadline,
                    )
                )
            ).scalars().all()
            created: list[tuple[Notification, uuid.UUID]] = []
            for task in tasks:
                assignee = await session.get(User, task.assignee_id)
                if not assignee or not assignee.is_active:
                    continue
                preferences = (assignee.settings or {}).get("preferences", {})
                if not preferences.get("notifications_enabled", True):
                    continue
                payload = f"task-reminder|{task.id}|{task.due_at.isoformat()}"
                exists = await session.execute(
                    select(Notification.id).where(
                        Notification.user_id == str(assignee.id),
                        Notification.payload == payload,
                    ).limit(1)
                )
                if exists.scalar_one_or_none():
                    continue
                notification = Notification(
                    user_id=str(assignee.id),
                    title="Tarea próxima a vencer",
                    message=f"'{task.title}' vence dentro de las próximas 24 horas."[:255],
                    type="task_reminder",
                    payload=payload,
                )
                session.add(notification)
                created.append((notification, assignee.id))

            if not created:
                return 0
            await session.commit()
            for notification, user_id in created:
                await session.refresh(notification)
                broadcast_notification(
                    user_id,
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
            return len(created)


async def task_escalation_loop() -> None:
    while True:
        try:
            count = await escalate_overdue_tasks()
            reminder_count = await remind_tasks_due_soon()
            if count:
                logger.info("Escalated %s overdue operational tasks", count)
            if reminder_count:
                logger.info("Sent %s operational task reminders", reminder_count)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Operational task escalation run failed")
        await asyncio.sleep(15 * 60)


@router.get(
    "/procura/{procura_id}/quotes",
    response_model=list[SupplierQuoteRead],
)
async def list_supplier_quotes(
    procura_id: uuid.UUID,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_supervisor_or_admin),
):
    procura = await session.get(Procura, procura_id)
    if not procura:
        raise HTTPException(status_code=404, detail="Solicitud de procura no encontrada.")
    result = await session.execute(
        select(SupplierQuote)
        .where(SupplierQuote.procura_id == procura_id)
        .order_by(SupplierQuote.amount.asc(), SupplierQuote.delivery_days.asc())
    )
    return result.scalars().all()


@router.get("/operations/supplier-workflow")
async def get_supplier_workflow_data(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_supervisor_or_admin),
):
    quotes = (
        await session.execute(
            select(SupplierQuote).order_by(SupplierQuote.created_at.desc())
        )
    ).scalars().all()
    orders = (
        await session.execute(
            select(ProcuraPurchaseOrder).order_by(ProcuraPurchaseOrder.created_at.desc())
        )
    ).scalars().all()
    return {
        "quotes": [SupplierQuoteRead.model_validate(quote) for quote in quotes],
        "orders": [PurchaseOrderRead.model_validate(order) for order in orders],
    }


@router.post(
    "/procura/{procura_id}/quotes",
    response_model=SupplierQuoteRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_supplier_quote(
    procura_id: uuid.UUID,
    quote_in: SupplierQuoteCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_supervisor_or_admin),
):
    procura = await session.get(Procura, procura_id)
    if not procura:
        raise HTTPException(status_code=404, detail="Solicitud de procura no encontrada.")
    if procura.status not in {"approved", "in_progress"}:
        raise HTTPException(
            status_code=409,
            detail="Las cotizaciones se registran después de aprobar la solicitud.",
        )
    supplier = await session.get(Company, quote_in.supplier_company_id)
    if not supplier or supplier.status.lower() not in {"activo", "active"}:
        raise HTTPException(status_code=404, detail="Proveedor activo no encontrado.")

    quote = SupplierQuote(
        procura_id=procura_id,
        supplier_company_id=supplier.id,
        reference=quote_in.reference,
        amount=quote_in.amount,
        currency=quote_in.currency.strip().upper(),
        delivery_days=quote_in.delivery_days,
        valid_until=quote_in.valid_until,
        notes=quote_in.notes,
        submitted_by_id=user.id,
    )
    session.add(quote)
    add_audit_entry(
        session,
        actor=user,
        action="procurement.quote_created",
        entity_type="supplier_quote",
        entity_id=str(quote.id),
        details={"procura_id": str(procura_id), "currency": quote.currency},
    )
    await session.commit()
    await session.refresh(quote)
    return quote


@router.get(
    "/procura/{procura_id}/purchase-orders",
    response_model=list[PurchaseOrderRead],
)
async def list_procura_purchase_orders(
    procura_id: uuid.UUID,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_supervisor_or_admin),
):
    procura = await session.get(Procura, procura_id)
    if not procura:
        raise HTTPException(status_code=404, detail="Solicitud de procura no encontrada.")
    result = await session.execute(
        select(ProcuraPurchaseOrder)
        .where(ProcuraPurchaseOrder.procura_id == procura_id)
        .order_by(ProcuraPurchaseOrder.created_at.desc())
    )
    return result.scalars().all()


@router.post(
    "/procura/{procura_id}/purchase-orders",
    response_model=PurchaseOrderRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_purchase_order_draft(
    procura_id: uuid.UUID,
    order_in: PurchaseOrderCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_supervisor_or_admin),
):
    procura = (
        await session.execute(
            select(Procura).where(Procura.id == procura_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not procura:
        raise HTTPException(status_code=404, detail="Solicitud de procura no encontrada.")
    if procura.status not in {"approved", "in_progress"}:
        raise HTTPException(status_code=409, detail="La solicitud aún no está aprobada.")
    quote = await session.get(SupplierQuote, order_in.quote_id)
    if not quote or quote.procura_id != procura_id:
        raise HTTPException(status_code=404, detail="Cotización no encontrada para esta solicitud.")
    if quote.valid_until and quote.valid_until < datetime.now(timezone.utc).date():
        raise HTTPException(status_code=409, detail="La cotización seleccionada está vencida.")

    existing_order = await session.execute(
        select(ProcuraPurchaseOrder).where(
            ProcuraPurchaseOrder.procura_id == procura_id,
            ProcuraPurchaseOrder.status.in_(("draft", "approved")),
        )
    )
    if existing_order.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="La solicitud ya tiene una orden activa.")

    order = ProcuraPurchaseOrder(
        procura_id=procura_id,
        quote_id=quote.id,
        created_by_id=user.id,
    )
    session.add(order)
    add_audit_entry(
        session,
        actor=user,
        action="procurement.purchase_order_drafted",
        entity_type="purchase_order",
        entity_id=str(order.id),
        details={"procura_id": str(procura_id), "quote_id": str(quote.id)},
    )
    admins = (
        await session.execute(
            select(User).where(User.is_active.is_(True), User.level == 1)
        )
    ).scalars().all()
    for admin in admins:
        session.add(
            Notification(
                user_id=str(admin.id),
                title="Orden de compra pendiente",
                message=f"Hay un borrador de orden para {procura.reference or procura.id}.",
                type="purchase_order",
                payload=f"purchase-order|{order.id}",
            )
        )
    await session.commit()
    await session.refresh(order)
    for admin in admins:
        broadcast_notification(
            admin.id,
            {
                "title": "Orden de compra pendiente",
                "message": f"Hay un borrador de orden para {procura.reference or procura.id}.",
                "type": "purchase_order",
                "payload": f"purchase-order|{order.id}",
            },
        )
    return order


@router.post(
    "/purchase-orders/{order_id}/approve",
    response_model=PurchaseOrderRead,
)
async def approve_purchase_order(
    order_id: uuid.UUID,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    if not (user.is_superuser or user.level == 1):
        raise HTTPException(status_code=403, detail="Solo un administrador puede aprobar la orden.")
    order = await session.get(ProcuraPurchaseOrder, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Borrador de orden no encontrado.")
    if order.status != "draft":
        raise HTTPException(status_code=409, detail="La orden ya no está pendiente de aprobación.")

    approved_at = utc_now_naive()
    result = await session.execute(
        update(ProcuraPurchaseOrder)
        .where(
            ProcuraPurchaseOrder.id == order_id,
            ProcuraPurchaseOrder.status == "draft",
        )
        .values(status="approved", approved_by_id=user.id, approved_at=approved_at)
    )
    if result.rowcount != 1:
        raise HTTPException(status_code=409, detail="La orden ya no está pendiente de aprobación.")
    procura = await session.get(Procura, order.procura_id)
    add_audit_entry(
        session,
        actor=user,
        action="procurement.purchase_order_approved",
        entity_type="purchase_order",
        entity_id=str(order.id),
        details={"procura_id": str(order.procura_id)},
    )
    notification = None
    if procura and procura.requester_id:
        notification = Notification(
            user_id=str(procura.requester_id),
            title="Orden de compra aprobada",
            message=f"El borrador de orden para {procura.reference or procura.id} fue aprobado.",
            type="purchase_order",
            payload=f"purchase-order|{order.id}",
        )
        session.add(notification)
    await session.commit()
    await session.refresh(order)
    if notification:
        await session.refresh(notification)
        broadcast_notification(
            uuid.UUID(notification.user_id),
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
    return order
