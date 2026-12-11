import uuid
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    title: str
    message: str
    type: str
    payload: Optional[str] = None
    read: bool
    created_at: datetime



class NotificationCreate(BaseModel):
    user_id: uuid.UUID
    title: str
    message: str
    type: Optional[str] = "info"


class NotificationUpdate(BaseModel):
    read: Optional[bool] = None
