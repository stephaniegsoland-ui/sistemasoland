import uuid
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


TaskStatus = Literal["open", "in_progress", "completed", "cancelled"]
TaskPriority = Literal["low", "normal", "high", "urgent"]


class OperationalTaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    description: Optional[str] = Field(default=None, max_length=4000)
    priority: TaskPriority = "normal"
    assignee_id: Optional[uuid.UUID] = None
    due_at: Optional[datetime] = None
    related_module: Optional[str] = Field(default=None, max_length=80)
    related_id: Optional[str] = Field(default=None, max_length=64)


class OperationalTaskUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=180)
    description: Optional[str] = Field(default=None, max_length=4000)
    status: Optional[TaskStatus] = None
    priority: Optional[TaskPriority] = None
    assignee_id: Optional[uuid.UUID] = None
    due_at: Optional[datetime] = None


class OperationalTaskBulkStatusUpdate(BaseModel):
    task_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    status: Literal["in_progress", "completed", "cancelled"]


class OperationalTaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    description: Optional[str]
    status: TaskStatus
    priority: TaskPriority
    created_by_id: uuid.UUID
    assignee_id: Optional[uuid.UUID]
    due_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]
    escalated_at: Optional[datetime]
    related_module: Optional[str]
    related_id: Optional[str]


class SupplierQuoteCreate(BaseModel):
    supplier_company_id: uuid.UUID
    reference: Optional[str] = Field(default=None, max_length=100)
    amount: float = Field(ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3, pattern=r"^[A-Za-z]{3}$")
    delivery_days: Optional[int] = Field(default=None, ge=0)
    valid_until: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=4000)


class SupplierQuoteRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    procura_id: uuid.UUID
    supplier_company_id: uuid.UUID
    reference: Optional[str]
    amount: float
    currency: str
    delivery_days: Optional[int]
    valid_until: Optional[date]
    notes: Optional[str]
    submitted_by_id: uuid.UUID
    created_at: datetime


class PurchaseOrderCreate(BaseModel):
    quote_id: uuid.UUID


class PurchaseOrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    procura_id: uuid.UUID
    quote_id: uuid.UUID
    status: Literal["draft", "approved", "cancelled"]
    created_by_id: uuid.UUID
    approved_by_id: Optional[uuid.UUID]
    created_at: datetime
    approved_at: Optional[datetime]
