import uuid
from typing import Optional, Dict, Any, List
from sqlmodel import SQLModel, Field, Column, JSON, Relationship
from sqlalchemy import Text
from datetime import date, datetime, timezone


class VehicleBase(SQLModel):
    license_plate: str = Field(unique=True, index=True, nullable=False)
    model: str = Field(nullable=False)
    km_actual: int = Field(default=0)
    status: str = Field(default="Activo")
    register_date: date = Field(default_factory=date.today)


class Vehicle(VehicleBase, table=True):
    __tablename__ = "vehicles"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="user.id")
    service_interval_km: Optional[int] = Field(default=None, ge=0)
    last_service_km: Optional[int] = Field(default=None, ge=0)
    records: List["FleetRecord"] = Relationship(back_populates="vehicle")


class TypeRecord(SQLModel, table=True):
    __tablename__ = "type_record"
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(unique=True, index=True)
    color_hex: Optional[str] = Field(default="#ffffff")
    icon: Optional[str] = Field(default="tool")

    record: List["FleetRecord"] = Relationship(back_populates="type_record")


class FleetRegistryBase(SQLModel):
    date: datetime = Field(default_factory=datetime.now)
    km: int = Field(description="Kilometraje del vehículo al momento del reporte")


class FleetRecord(SQLModel, table=True):
    __tablename__ = "fleet_record"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)

    vehicle_id: uuid.UUID = Field(foreign_key="vehicles.id", nullable=False)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False)

    type_id: int = Field(foreign_key="type_record.id", nullable=False)
    details: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))

    vehicle: Optional["Vehicle"] = Relationship(back_populates="records")
    type_record: Optional["TypeRecord"] = Relationship(back_populates="record")


class VehicleInspection(SQLModel, table=True):
    __tablename__ = "vehicle_inspection"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)

    vehicle_id: uuid.UUID = Field(foreign_key="vehicles.id", nullable=False)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False)
    username: Optional[str] = Field(default=None, nullable=True)

    before_image: str
    after_image: str
    diff_image: Optional[str] = None
    before_images: Optional[List[str]] = Field(default=None, sa_column=Column(JSON))
    after_images: Optional[List[str]] = Field(default=None, sa_column=Column(JSON))
    fuel_level: Optional[str] = None
    tire_condition: Optional[str] = None
    summary_tags: Optional[List[str]] = Field(default=None, sa_column=Column(JSON))
    report: str = Field(default="", sa_column=Column(Text, nullable=False))
    score: float = Field(default=0.0)
    change_percent: float = Field(default=0.0)
    notes: Optional[str] = None
    pdf_file: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.now)


class VehicleTelemetry(SQLModel, table=True):
    __tablename__ = "vehicle_telemetry"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    vehicle_id: uuid.UUID = Field(foreign_key="vehicles.id", nullable=False, index=True)
    device_id: Optional[str] = Field(default=None, max_length=100, index=True)
    recorded_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        nullable=False,
        index=True,
    )
    latitude: Optional[float] = Field(default=None)
    longitude: Optional[float] = Field(default=None)
    fuel_percent: Optional[float] = Field(default=None)
    engine_temperature_c: Optional[float] = Field(default=None)
    speed_kmh: Optional[float] = Field(default=None)
    odometer_km: Optional[float] = Field(default=None)
    ignition_on: bool = Field(default=False)
