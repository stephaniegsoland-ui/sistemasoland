import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, JSON, Text
from sqlmodel import Field, SQLModel

from app.models.operations import utc_now_naive


class CalendarMeeting(SQLModel, table=True):
    __tablename__ = "calendar_meetings"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    title: str = Field(max_length=180, index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    starts_at: datetime = Field(index=True)
    ends_at: datetime = Field(index=True)
    organizer_id: uuid.UUID = Field(foreign_key="user.id", index=True)
    attendee_ids: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    room_name: str = Field(max_length=100, unique=True, index=True)
    status: str = Field(default="scheduled", max_length=16, index=True)
    created_at: datetime = Field(default_factory=utc_now_naive)
