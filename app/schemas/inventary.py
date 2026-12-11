import uuid
from typing import Dict, Any, Optional
from pydantic import BaseModel, ConfigDict, Field


class CategoryRead(BaseModel):
    id: int
    name: str
    color_hex: str
    icon: str


class CategoryCreate(BaseModel):
    name: str
    color_hex: str
    icon: Optional[str] = "box"


class ItemInventaryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    quantity: int
    minimum_quantity: int = 5
    attribute: Dict[str, Any]
    category_id: int
    category: Optional[CategoryRead] = None



class ItemInventaryCreate(BaseModel):
    name: str
    quantity: int
    minimum_quantity: int = Field(default=5, ge=0)
    category_id: int
    attribute: Dict[str, Any] = {}


class InventoryMinimumUpdate(BaseModel):
    minimum_quantity: int = Field(ge=0)


class InventoryImportItem(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    quantity: int = Field(ge=0)
    minimum_quantity: Optional[int] = Field(default=None, ge=0)
    attribute: Dict[str, Any] = {}


class InventoryImportRequest(BaseModel):
    category_id: int
    items: list[InventoryImportItem] = Field(min_length=1, max_length=500)
