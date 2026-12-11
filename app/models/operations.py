import uuid
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import Column, Float, String, Text
from sqlmodel import Field, SQLModel


def utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class OperationalTask(SQLModel, table=True):
    __tablename__ = "operational_tasks"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    title: str = Field(max_length=180, index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    status: str = Field(default="open", max_length=24, index=True)
    priority: str = Field(default="normal", max_length=16)
    created_by_id: uuid.UUID = Field(foreign_key="user.id", index=True)
    assignee_id: Optional[uuid.UUID] = Field(default=None, foreign_key="user.id", index=True)
    due_at: Optional[datetime] = Field(default=None, index=True)
    created_at: datetime = Field(default_factory=utc_now_naive, index=True)
    updated_at: datetime = Field(default_factory=utc_now_naive)
    completed_at: Optional[datetime] = Field(default=None)
    escalated_at: Optional[datetime] = Field(default=None)
    related_module: Optional[str] = Field(default=None, max_length=80)
    related_id: Optional[str] = Field(default=None, max_length=64)


class ProcuraStatusEvent(SQLModel, table=True):
    __tablename__ = "procura_status_events"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    procura_id: uuid.UUID = Field(foreign_key="procura.id", index=True)
    from_status: Optional[str] = Field(default=None, max_length=32)
    to_status: str = Field(max_length=32, index=True)
    changed_by_user_id: uuid.UUID = Field(foreign_key="user.id", index=True)
    changed_at: datetime = Field(default_factory=utc_now_naive, index=True)


class SupplierQuote(SQLModel, table=True):
    __tablename__ = "supplier_quotes"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    procura_id: uuid.UUID = Field(foreign_key="procura.id", index=True)
    supplier_company_id: uuid.UUID = Field(foreign_key="companies.id", index=True)
    reference: Optional[str] = Field(default=None, max_length=100)
    amount: float = Field(sa_column=Column(Float, nullable=False))
    currency: str = Field(default="USD", max_length=3)
    delivery_days: Optional[int] = Field(default=None, ge=0)
    valid_until: Optional[date] = Field(default=None)
    notes: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    submitted_by_id: uuid.UUID = Field(foreign_key="user.id")
    created_at: datetime = Field(default_factory=utc_now_naive, index=True)


class ProcuraPurchaseOrder(SQLModel, table=True):
    __tablename__ = "procura_purchase_orders"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    procura_id: uuid.UUID = Field(foreign_key="procura.id", index=True)
    quote_id: uuid.UUID = Field(foreign_key="supplier_quotes.id", unique=True)
    status: str = Field(default="draft", max_length=24, index=True)
    created_by_id: uuid.UUID = Field(foreign_key="user.id")
    approved_by_id: Optional[uuid.UUID] = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utc_now_naive)
    approved_at: Optional[datetime] = Field(default=None)
