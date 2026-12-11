import uuid
from typing import Optional, Dict, Any, List
from pydantic import BaseModel, ConfigDict, Field as PydanticField
from datetime import date, datetime


class VehicleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    license_plate: str
    model: str
    km_actual: int
    status: str
    register_date: date
    user_id: Optional[uuid.UUID] = None
    service_interval_km: Optional[int] = None
    last_service_km: Optional[int] = None



class VehicleCreate(BaseModel):
    license_plate: str
    model: str
    km_actual: int = 0
    status: str = "Activo"
    register_date: date = date.today()
    user_id: Optional[uuid.UUID] = None
    service_interval_km: Optional[int] = PydanticField(default=None, ge=0)
    last_service_km: Optional[int] = PydanticField(default=None, ge=0)


class VehicleUpdate(BaseModel):
    license_plate: Optional[str] = None
    model: Optional[str] = None
    km_actual: Optional[int] = PydanticField(default=None, ge=0)
    status: Optional[str] = None
    user_id: Optional[uuid.UUID] = None
    service_interval_km: Optional[int] = PydanticField(default=None, ge=0)
    last_service_km: Optional[int] = PydanticField(default=None, ge=0)


class ServiceCompletion(BaseModel):
    service_km: Optional[int] = PydanticField(default=None, ge=0)


class TypeRecordRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    color_hex: str
    icon: str



class TypeRecordCreate(BaseModel):
    name: str
    color_hex: Optional[str] = "#ffffff"
    icon: Optional[str] = "tool"


class FleetRecordRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    date: datetime
    km: int
    vehicle_id: uuid.UUID
    user_id: uuid.UUID
    type_id: int
    type_record: Optional[TypeRecordRead] = None
    details: Dict[str, Any]



class VehicleInspectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    vehicle_id: uuid.UUID
    user_id: uuid.UUID
    before_image: str
    after_image: str
    before_images: Optional[List[str]] = None
    after_images: Optional[List[str]] = None
    diff_image: Optional[str] = None
    report: str
    score: float
    change_percent: float
    fuel_level: Optional[str] = None
    tire_condition: Optional[str] = None
    summary_tags: Optional[List[str]] = None
    notes: Optional[str] = None
    analysis_engine: Optional[str] = None
    analysis_mode: Optional[str] = None
    issues: Optional[List[Dict[str, Any]]] = None
    recommendations: Optional[List[str]] = None
    pdf_file: Optional[str] = None
    created_at: datetime



class FleetRecordCreate(BaseModel):
    type_id: int
    km: int
    details: Dict[str, Any] = {}


class VehicleTelemetryCreate(BaseModel):
    vehicle_id: uuid.UUID
    device_id: Optional[str] = None
    recorded_at: Optional[datetime] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    fuel_percent: Optional[float] = None
    engine_temperature_c: Optional[float] = None
    speed_kmh: Optional[float] = None
    odometer_km: Optional[float] = None
    ignition_on: bool = False


class VehicleTelemetryRead(VehicleTelemetryCreate):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
