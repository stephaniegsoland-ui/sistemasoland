import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CalendarEventRead(BaseModel):
    id: str
    title: str
    description: Optional[str] = None
    starts_at: datetime
    ends_at: Optional[datetime] = None
    event_type: Literal["task", "document", "procurement", "maintenance", "meeting"]
    status: str
    source_url: str
    all_day: bool = False
    video_url: Optional[str] = None


class CalendarMeetingCreate(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    description: Optional[str] = Field(default=None, max_length=4000)
    starts_at: datetime
    ends_at: datetime
    attendee_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def validate_schedule(self):
        if self.starts_at.tzinfo is None or self.ends_at.tzinfo is None:
            raise ValueError("Las fechas de la reunión deben incluir zona horaria.")
        duration = self.ends_at - self.starts_at
        if duration.total_seconds() <= 0 or duration.total_seconds() > 8 * 60 * 60:
            raise ValueError("La reunión debe durar entre 1 minuto y 8 horas.")
        if not self.title.strip():
            raise ValueError("El título de la reunión no puede estar vacío.")
        return self


class CalendarMeetingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    description: Optional[str]
    starts_at: datetime
    ends_at: datetime
    organizer_id: uuid.UUID
    organizer_name: str
    attendee_ids: list[str]
    status: Literal["scheduled", "cancelled"]
    video_url: str


class CalendarParticipantRead(BaseModel):
    id: uuid.UUID
    name: str


class CalendarMeetingStatusUpdate(BaseModel):
    status: Literal["cancelled"]
