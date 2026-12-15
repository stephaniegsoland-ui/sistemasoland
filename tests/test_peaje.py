import unittest
import uuid

from fastapi.testclient import TestClient

from app.core.auth import current_active_user
from app.main import app
from app.models.user import User


class PeajeApiTests(unittest.TestCase):
    def test_peaje_is_persisted_and_listed(self):
        user = User(
            id=uuid.uuid4(),
            username="peaje-user",
            email=f"{uuid.uuid4()}@example.com",
            hashed_password="hashed",
            level=3,
            is_active=True,
            is_superuser=False,
            is_verified=True,
        )
        app.dependency_overrides[current_active_user] = lambda: user
        client = TestClient(app)

        try:
            response = client.post(
                "/api/admin/peaje/",
                data={
                    "driver": "Chofer prueba",
                    "vehicle": "Camión prueba",
                    "plate": "ABC-123",
                    "route": "Ruta prueba",
                    "amount": "250",
                    "date": "2026-12-15",
                    "type": "ida",
                    "notes": "Prueba real",
                },
                files={"file": ("factura.jpg", b"\xff\xd8\xff", "image/jpeg")},
            )
            self.assertEqual(response.status_code, 201, response.text)
            created = response.json()
            self.assertEqual(created["driver"], "Chofer prueba")
            self.assertEqual(created["status"], "pendiente")

            list_response = client.get("/api/admin/peaje/")
            self.assertEqual(list_response.status_code, 200, list_response.text)
            self.assertTrue(
                any(item["id"] == created["id"] for item in list_response.json())
            )
        finally:
            app.dependency_overrides.clear()


if __name__ == "__main__":
    unittest.main()
