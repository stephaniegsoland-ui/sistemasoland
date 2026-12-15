import asyncio
import os
import unittest
import uuid
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.api.endpoints.assistant import _build_local_answer
from app.main import app
from app.core.auth import current_active_user
from app.core.db import get_async_session
from app.models.user import User


class ChatApiTests(unittest.TestCase):
    def _override_current_user(self):
        return User(
            id=uuid.uuid4(),
            username="chatuser",
            email="chatuser@example.com",
            hashed_password="hashed",
            level=3,
            department="Operaciones",
            nombre_completo="Usuario Chat",
            cargo="Analista",
            is_active=True,
            is_superuser=False,
            is_verified=True,
        )

    def test_chat_api_supports_messages_with_report_metadata(self):
        app.dependency_overrides[current_active_user] = self._override_current_user
        client = TestClient(app)

        try:
            response = client.post(
                "/api/chat/",
                json={
                    "content": "Necesito la información del reporte de seguridad del turno.",
                    "message_type": "question",
                    "reference_title": "Reporte de seguridad",
                    "reference_url": "/dashboard/seguridad-permisos",
                },
            )

            self.assertEqual(response.status_code, 201, response.text)
            body = response.json()
            self.assertEqual(body["message_type"], "question")
            self.assertEqual(body["reference_title"], "Reporte de seguridad")
            self.assertEqual(body["reference_url"], "/dashboard/seguridad-permisos")

            list_response = client.get("/api/chat/")
            self.assertEqual(list_response.status_code, 200, list_response.text)
            items = list_response.json()
            self.assertTrue(any(item["content"] == body["content"] for item in items))
        finally:
            app.dependency_overrides.clear()

    def test_chat_message_creates_notification_for_recipient(self):
        sender = self._override_current_user()
        recipient = User(
            id=uuid.uuid4(),
            username=f"recipient-{uuid.uuid4().hex[:8]}",
            email=f"{uuid.uuid4()}@example.com",
            hashed_password="hashed",
            level=3,
            department="Operaciones",
            nombre_completo="Usuario Destinatario",
            cargo="Analista",
            is_active=True,
            is_superuser=False,
            is_verified=True,
        )

        async def persist_recipient():
            async for session in get_async_session():
                session.add(recipient)
                await session.commit()
                break

        asyncio.run(persist_recipient())
        app.dependency_overrides[current_active_user] = lambda: sender
        client = TestClient(app)

        try:
            create_response = client.post(
                "/api/chat/",
                json={
                    "content": "Tienes un mensaje nuevo de prueba.",
                    "message_type": "info",
                    "recipient_id": str(recipient.id),
                },
            )
            self.assertEqual(create_response.status_code, 201, create_response.text)

            notifications_response = client.get("/api/notifications/")
            self.assertEqual(notifications_response.status_code, 200, notifications_response.text)
            items = notifications_response.json()
            self.assertTrue(any(item["message"].startswith("chatuser:") for item in items))
        finally:
            app.dependency_overrides.clear()

    def test_chat_groups_scope_messages_and_admin_controls(self):
        creator = self._override_current_user()
        creator.username = f"group-admin-{uuid.uuid4().hex[:8]}"
        creator.email = f"{uuid.uuid4()}@example.com"
        member = self._override_current_user()
        member.username = f"group-member-{uuid.uuid4().hex[:8]}"
        member.email = f"{uuid.uuid4()}@example.com"
        outsider = self._override_current_user()
        outsider.username = f"group-outsider-{uuid.uuid4().hex[:8]}"
        outsider.email = f"{uuid.uuid4()}@example.com"

        async def persist_users():
            async for session in get_async_session():
                session.add_all([creator, member, outsider])
                await session.commit()
                break

        asyncio.run(persist_users())
        app.dependency_overrides[current_active_user] = lambda: creator
        client = TestClient(app)
        try:
            create_group = client.post(
                "/api/chat/groups",
                json={"name": "Turno de operaciones", "member_ids": [str(member.id)]},
            )
            self.assertEqual(create_group.status_code, 201, create_group.text)
            group = create_group.json()
            self.assertEqual(group["member_count"], 2)
            self.assertTrue(group["is_admin"])

            create_message = client.post(
                "/api/chat/",
                json={"content": "Mensaje exclusivo del grupo", "group_id": group["id"]},
            )
            self.assertEqual(create_message.status_code, 201, create_message.text)

            app.dependency_overrides[current_active_user] = lambda: member
            member_messages = client.get("/api/chat/").json()
            self.assertTrue(any(item["content"] == "Mensaje exclusivo del grupo" for item in member_messages))
            denied_update = client.patch(
                f"/api/chat/groups/{group['id']}",
                json={"name": "Nombre no autorizado"},
            )
            self.assertEqual(denied_update.status_code, 403, denied_update.text)

            app.dependency_overrides[current_active_user] = lambda: outsider
            outsider_messages = client.get("/api/chat/").json()
            self.assertFalse(any(item["content"] == "Mensaje exclusivo del grupo" for item in outsider_messages))
            self.assertEqual(client.get("/api/chat/groups").json(), [])
        finally:
            app.dependency_overrides.clear()

    def test_chat_search_pins_and_reactions(self):
        sender = self._override_current_user()
        sender.username = f"chat-{uuid.uuid4().hex[:8]}"
        sender.email = f"{uuid.uuid4()}@example.com"
        search_token = f"UniqueChatSearchToken{uuid.uuid4().hex}"
        app.dependency_overrides[current_active_user] = lambda: sender
        client = TestClient(app)

        try:
            create_response = client.post(
                "/api/chat/",
                json={"content": search_token, "message_type": "info"},
            )
            self.assertEqual(create_response.status_code, 201, create_response.text)
            message_id = create_response.json()["id"]

            search_response = client.get(
                "/api/chat/search",
                params={"q": search_token, "conversation_id": "group"},
            )
            self.assertEqual(search_response.status_code, 200, search_response.text)
            self.assertEqual([item["id"] for item in search_response.json()], [message_id])

            reply_response = client.post(
                "/api/chat/",
                json={
                    "content": "Reply to the unique test message",
                    "message_type": "info",
                    "reply_to_id": message_id,
                },
            )
            self.assertEqual(reply_response.status_code, 201, reply_response.text)
            self.assertEqual(reply_response.json()["reply_to"]["content"], search_token)

            pin_response = client.post(
                "/api/chat/pins",
                json={"conversation_id": "group", "pinned": True},
            )
            self.assertEqual(pin_response.status_code, 200, pin_response.text)
            self.assertIn("group", client.get("/api/chat/pins").json()["conversation_ids"])

            reaction_response = client.post(
                f"/api/chat/messages/{message_id}/reactions",
                json={"emoji": "👍"},
            )
            self.assertEqual(reaction_response.status_code, 200, reaction_response.text)
            self.assertEqual(reaction_response.json(), [{"emoji": "👍", "count": 1, "reacted_by_me": True}])
        finally:
            app.dependency_overrides.clear()

    def test_private_chat_unread_count_and_read_receipt(self):
        sender = self._override_current_user()
        sender.username = f"chat-{uuid.uuid4().hex[:8]}"
        sender.email = f"{uuid.uuid4()}@example.com"
        recipient = self._override_current_user()
        recipient.username = f"recipient-{uuid.uuid4().hex[:8]}"
        recipient.email = f"{uuid.uuid4()}@example.com"

        async def persist_recipient():
            async for session in get_async_session():
                session.add(recipient)
                await session.commit()
                break

        asyncio.run(persist_recipient())
        app.dependency_overrides[current_active_user] = lambda: sender
        client = TestClient(app)

        try:
            create_response = client.post(
                "/api/chat/",
                json={
                    "content": "Private receipt test",
                    "message_type": "info",
                    "recipient_id": str(recipient.id),
                },
            )
            self.assertEqual(create_response.status_code, 201, create_response.text)
            message_id = create_response.json()["id"]

            app.dependency_overrides[current_active_user] = lambda: recipient
            unread_response = client.get("/api/chat/unread")
            self.assertEqual(unread_response.status_code, 200, unread_response.text)
            self.assertEqual(unread_response.json()["users"][str(sender.id)], 1)

            read_response = client.post(
                "/api/chat/read",
                json={"message_ids": [message_id]},
            )
            self.assertEqual(read_response.status_code, 200, read_response.text)
            self.assertEqual(read_response.json()["read_message_ids"], [message_id])
        finally:
            app.dependency_overrides.clear()

    def test_chat_message_edit_and_delete(self):
        sender = self._override_current_user()
        sender.username = f"chat-{uuid.uuid4().hex[:8]}"
        sender.email = f"{uuid.uuid4()}@example.com"
        app.dependency_overrides[current_active_user] = lambda: sender
        client = TestClient(app)

        try:
            create_response = client.post(
                "/api/chat/",
                json={"content": "Original message", "message_type": "info"},
            )
            self.assertEqual(create_response.status_code, 201, create_response.text)
            message_id = create_response.json()["id"]

            edit_response = client.patch(
                f"/api/chat/messages/{message_id}",
                json={"content": "Updated message"},
            )
            self.assertEqual(edit_response.status_code, 200, edit_response.text)
            self.assertEqual(edit_response.json()["content"], "Updated message")
            self.assertIsNotNone(edit_response.json()["edited_at"])

            delete_response = client.delete(f"/api/chat/messages/{message_id}")
            self.assertEqual(delete_response.status_code, 200, delete_response.text)
            self.assertTrue(delete_response.json()["is_deleted"])
            self.assertEqual(delete_response.json()["content"], "Mensaje eliminado")

            search_response = client.get(
                "/api/chat/search",
                params={"q": "Updated message", "conversation_id": "group"},
            )
            self.assertEqual(search_response.status_code, 200, search_response.text)
            self.assertFalse(any(item["id"] == message_id for item in search_response.json()))
        finally:
            app.dependency_overrides.clear()

    def test_assistant_reports_live_business_data(self):
        snapshot = {
            "companies_count": 3,
            "vehicles_count": 12,
            "company_rifs": ["J-12345678-9", "V-98765432-1", "G-11111111-1"],
            "pending_retention_total": 4250.5,
            "pending_retention_count": 4,
        }

        retention_answer = _build_local_answer("¿Cuáles son mis retenciones pendientes y por cobrar?", snapshot)
        rif_answer = _build_local_answer("Dime el rif de mis empresas registradas", snapshot)
        vehicle_answer = _build_local_answer("Cuántos vehículos tengo registrados", snapshot)

        self.assertIn("4250.50", retention_answer)
        self.assertIn("J-12345678-9", rif_answer)
        self.assertIn("12", vehicle_answer)

    def test_assistant_combines_retentions_rifs_and_vehicles_in_one_answer(self):
        snapshot = {
            "companies_count": 3,
            "vehicles_count": 12,
            "company_rifs": ["J-12345678-9", "V-98765432-1", "G-11111111-1"],
            "pending_retention_total": 4250.5,
            "pending_retention_count": 4,
        }

        answer = _build_local_answer(
            "Necesito saber mis retenciones pendientes por cobrar, el rif de mis empresas registradas y cuántos vehículos tengo registrados",
            snapshot,
        )

        self.assertIn("4", answer)
        self.assertIn("4250.50", answer)
        self.assertIn("J-12345678-9", answer)
        self.assertIn("12", answer)

    def test_assistant_reports_no_pending_retentions_when_count_is_zero(self):
        snapshot = {
            "companies_count": 2,
            "vehicles_count": 7,
            "company_rifs": ["J-12345678-9", "V-98765432-1"],
            "pending_retention_total": 0,
            "pending_retention_count": 0,
        }

        answer = _build_local_answer("tengo retenciones pendientes", snapshot)

        self.assertIn("No tienes retenciones pendientes por cobrar", answer)
        self.assertNotIn("Tienes 0", answer)

    def test_assistant_endpoint_uses_backend_ai_when_available(self):
        app.dependency_overrides[current_active_user] = self._override_current_user
        client = TestClient(app)

        fake_response = {
            "choices": [{
                "message": {
                    "content": "El módulo de stock controla inventario y existencias."
                }
            }]
        }

        try:
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-key"}), patch(
                "app.api.endpoints.assistant.httpx.AsyncClient.post",
                new_callable=AsyncMock,
            ) as mock_post:
                mock_post.return_value.raise_for_status.return_value = None
                mock_post.return_value.json.return_value = fake_response

                response = client.post(
                    "/api/assistant/ask",
                    json={"question": "¿Qué hace el módulo de stock?"},
                )

                self.assertEqual(response.status_code, 200, response.text)
                body = response.json()
                self.assertIn("stock", body["answer"].lower())
                self.assertEqual(body["provider"], "deepseek")
        finally:
            app.dependency_overrides.clear()


if __name__ == '__main__':
    unittest.main()
