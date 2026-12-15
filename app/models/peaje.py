import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Field, SQLModel


class Peaje(SQLModel, table=True):
    __tablename__ = "peajes"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    driver: str = Field(nullable=False)
    vehicle: Optional[str] = Field(default=None, nullable=True)
    plate: Optional[str] = Field(default=None, nullable=True)
    route: Optional[str] = Field(default=None, nullable=True)
    amount: float = Field(default=0.0, nullable=False)
    date: Optional[str] = Field(default=None, nullable=True)
    type: Optional[str] = Field(default=None, nullable=True)
    notes: Optional[str] = Field(default=None, nullable=True)
    file_path: str = Field(nullable=False)
    status: str = Field(default="pendiente", nullable=False)
    created_by: Optional[uuid.UUID] = Field(default=None, nullable=True)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        nullable=False,
    )
