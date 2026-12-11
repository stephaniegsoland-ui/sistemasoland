import unittest
import uuid
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy import select

from app.api.endpoints.vehicle import ingest_vehicle_telemetry
from app.models.notification import Notification
from app.models.user import User
from app.models.vehicle import Vehicle, VehicleTelemetry
from app.schemas.vehicle import VehicleTelemetryCreate


class VehicleTelemetryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Vehicle.__table__.create)
            await connection.run_sync(VehicleTelemetry.__table__.create)
            await connection.run_sync(Notification.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_threshold_alerts_are_sent_only_when_crossed(self):
        user = User(id=uuid.uuid4(), level=2)
        vehicle = Vehicle(
            license_plate="TEST-001",
            model="Camion",
            km_actual=9500,
            service_interval_km=1000,
            last_service_km=9000,
        )

        async with self.session_factory() as session:
            session.add(vehicle)
            await session.commit()
            with patch("app.api.endpoints.vehicle.broadcast_notification"):
                await ingest_vehicle_telemetry(
                    VehicleTelemetryCreate(
                        vehicle_id=vehicle.id,
                        fuel_percent=10,
                        odometer_km=10000,
                    ),
                    session,
                    user,
                )
                await ingest_vehicle_telemetry(
                    VehicleTelemetryCreate(
                        vehicle_id=vehicle.id,
                        fuel_percent=10,
                        odometer_km=10100,
                    ),
                    session,
                    user,
                )
            notifications = (await session.execute(select(Notification))).scalars().all()

        self.assertEqual(len(notifications), 1)
        self.assertIn("Combustible bajo", notifications[0].message)
        self.assertIn("Mantenimiento preventivo", notifications[0].message)

    async def test_telemetry_rejects_out_of_range_location(self):
        user = User(id=uuid.uuid4(), level=2)
        vehicle = Vehicle(license_plate="TEST-002", model="Camion")

        async with self.session_factory() as session:
            session.add(vehicle)
            await session.commit()
            with self.assertRaises(HTTPException) as context:
                await ingest_vehicle_telemetry(
                    VehicleTelemetryCreate(
                        vehicle_id=vehicle.id,
                        latitude=91,
                    ),
                    session,
                    user,
                )

        self.assertEqual(context.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
