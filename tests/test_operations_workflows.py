import uuid
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import select

from app.api.endpoints.operations import (
    approve_purchase_order,
    bulk_update_task_status,
    create_operational_task,
    create_purchase_order_draft,
    create_supplier_quote,
    escalate_overdue_tasks,
    list_operational_tasks,
    remind_tasks_due_soon,
)
from app.models.company import Company
from app.models.notification import Notification
from app.models.operations import OperationalTask, ProcuraPurchaseOrder, SupplierQuote
from app.models.procura import Procura
from app.models.settings import AuditLog
from app.models.user import User
from app.schemas.operations import (
    OperationalTaskCreate,
    OperationalTaskBulkStatusUpdate,
    PurchaseOrderCreate,
    SupplierQuoteCreate,
)


def make_user(level: int) -> User:
    suffix = uuid.uuid4().hex[:8]
    return User(
        id=uuid.uuid4(),
        username=f"user_{suffix}",
        email=f"{suffix}@example.com",
        hashed_password="test-hash",
        level=level,
        is_active=True,
    )


class OperationsWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            for model in (
                User,
                Company,
                Procura,
                SupplierQuote,
                ProcuraPurchaseOrder,
                OperationalTask,
                Notification,
                AuditLog,
            ):
                await connection.run_sync(model.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_supervisor_can_assign_task_and_overdue_escalation_is_idempotent(self):
        supervisor = make_user(2)
        assignee = make_user(3)
        due_at = datetime.now(timezone.utc) - timedelta(days=2)
        async with self.session_factory() as session:
            session.add_all([supervisor, assignee])
            await session.commit()
            with patch("app.api.endpoints.operations.broadcast_notification"):
                task = await create_operational_task(
                    OperationalTaskCreate(
                        title="Revisar equipo",
                        assignee_id=assignee.id,
                        due_at=due_at,
                    ),
                    session,
                    supervisor,
                )

        with patch("app.api.endpoints.operations.engine", self.engine), patch(
            "app.api.endpoints.operations.broadcast_notification"
        ):
            self.assertEqual(await escalate_overdue_tasks(), 1)
            self.assertEqual(await escalate_overdue_tasks(), 0)

        async with self.session_factory() as session:
            refreshed = await session.get(OperationalTask, task.id)
            notifications = (await session.execute(select(Notification))).scalars().all()
            escalation_notifications = [
                notification
                for notification in notifications
                if notification.type == "task_escalation"
            ]
        self.assertIsNotNone(refreshed.escalated_at)
        self.assertEqual(len(escalation_notifications), 1)
        self.assertEqual(escalation_notifications[0].user_id, str(supervisor.id))

    async def test_supplier_quote_creates_draft_then_requires_admin_approval(self):
        supervisor = make_user(2)
        admin = make_user(1)
        operator = make_user(3)
        company = Company(name="Proveedor", rif=f"J-{uuid.uuid4().hex[:8]}")
        procurement = Procura(status="approved", items=[], attribute={})
        async with self.session_factory() as session:
            session.add_all([supervisor, admin, company, procurement])
            await session.commit()
            await session.refresh(company)
            await session.refresh(procurement)
            expired_quote = await create_supplier_quote(
                procurement.id,
                SupplierQuoteCreate(
                    supplier_company_id=company.id,
                    amount=50,
                    valid_until=date.today() - timedelta(days=1),
                ),
                session,
                supervisor,
            )
            with self.assertRaises(HTTPException) as expired_context:
                await create_purchase_order_draft(
                    procurement.id,
                    PurchaseOrderCreate(quote_id=expired_quote.id),
                    session,
                    supervisor,
                )
            quote = await create_supplier_quote(
                procurement.id,
                SupplierQuoteCreate(
                    supplier_company_id=company.id,
                    amount=125.5,
                    currency="usd",
                    delivery_days=3,
                ),
                session,
                supervisor,
            )
            order = await create_purchase_order_draft(
                procurement.id,
                PurchaseOrderCreate(quote_id=quote.id),
                session,
                supervisor,
            )
            draft_status = order.status
            with self.assertRaises(HTTPException) as role_context:
                await approve_purchase_order(order.id, session, operator)
            approved = await approve_purchase_order(order.id, session, admin)
            with self.assertRaises(HTTPException) as context:
                await approve_purchase_order(order.id, session, admin)

        self.assertEqual(draft_status, "draft")
        self.assertEqual(approved.approved_by_id, admin.id)
        self.assertEqual(approved.status, "approved")
        self.assertEqual(context.exception.status_code, 409)
        self.assertEqual(expired_context.exception.status_code, 409)
        self.assertEqual(role_context.exception.status_code, 403)

    async def test_operator_cannot_assign_task_to_another_user(self):
        operator = make_user(3)
        other_user = make_user(3)
        async with self.session_factory() as session:
            session.add_all([operator, other_user])
            await session.commit()
            with self.assertRaises(HTTPException) as context:
                await create_operational_task(
                    OperationalTaskCreate(
                        title="Tarea ajena",
                        assignee_id=other_user.id,
                    ),
                    session,
                    operator,
                )
        self.assertEqual(context.exception.status_code, 403)

    async def test_task_list_requires_module_permission(self):
        operator = make_user(3)
        operator.permissions = []
        async with self.session_factory() as session:
            with self.assertRaises(HTTPException) as context:
                await list_operational_tasks(None, session, operator)

        self.assertEqual(context.exception.status_code, 403)

    async def test_bulk_task_status_requires_manager_and_records_audit(self):
        supervisor = make_user(2)
        operator = make_user(3)
        task = OperationalTask(title="Inspeccionar unidad", created_by_id=supervisor.id)
        async with self.session_factory() as session:
            session.add_all([supervisor, operator, task])
            await session.commit()
            payload = OperationalTaskBulkStatusUpdate(
                task_ids=[task.id],
                status="completed",
            )
            with self.assertRaises(HTTPException) as context:
                await bulk_update_task_status(payload, session, operator)
            updated = await bulk_update_task_status(payload, session, supervisor)
            audit_entries = (await session.execute(select(AuditLog))).scalars().all()

        self.assertEqual(context.exception.status_code, 403)
        self.assertEqual(updated[0].status, "completed")
        self.assertIsNotNone(updated[0].completed_at)
        self.assertEqual(len(audit_entries), 1)
        self.assertEqual(audit_entries[0].action, "task.bulk_status_updated")
        self.assertEqual(audit_entries[0].details["count"], 1)

    async def test_due_task_reminder_is_sent_once(self):
        assignee = make_user(3)
        task = OperationalTask(
            title="Entregar informe",
            created_by_id=assignee.id,
            assignee_id=assignee.id,
            due_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        async with self.session_factory() as session:
            session.add_all([assignee, task])
            await session.commit()

        with patch("app.api.endpoints.operations.engine", self.engine), patch(
            "app.api.endpoints.operations.broadcast_notification"
        ) as broadcast:
            self.assertEqual(await remind_tasks_due_soon(), 1)
            self.assertEqual(await remind_tasks_due_soon(), 0)

        async with self.session_factory() as session:
            notifications = (await session.execute(select(Notification))).scalars().all()
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0].type, "task_reminder")
        self.assertTrue(notifications[0].payload.startswith(f"task-reminder|{task.id}|"))
        self.assertEqual(broadcast.call_count, 1)


if __name__ == "__main__":
    unittest.main()
