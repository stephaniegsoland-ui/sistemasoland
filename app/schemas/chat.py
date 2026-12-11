import uuid
from datetime import datetime
from pydantic import BaseModel, Field


class ChatMessageCreate(BaseModel):
    content: str = Field(default="", max_length=2000)
    message_type: str = Field(default="info")
    reference_title: str | None = None
    reference_url: str | None = None
    recipient_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    reply_to_id: uuid.UUID | None = None


class ChatAttachmentRead(BaseModel):
    id: uuid.UUID
    filename: str
    content_type: str
    file_size: int
    url: str


class ChatReactionRead(BaseModel):
    emoji: str
    count: int
    reacted_by_me: bool


class ChatMessagePreview(BaseModel):
    id: uuid.UUID
    content: str
    sender_username: str | None = None


class ChatMessageRead(BaseModel):
    id: uuid.UUID
    content: str
    sender_id: uuid.UUID
    recipient_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    created_at: datetime
    sender_username: str | None = None
    message_type: str = "info"
    reference_title: str | None = None
    reference_url: str | None = None
    reply_to_id: uuid.UUID | None = None
    reply_to: ChatMessagePreview | None = None
    edited_at: datetime | None = None
    is_deleted: bool = False
    attachments: list[ChatAttachmentRead] = Field(default_factory=list)
    reactions: list[ChatReactionRead] = Field(default_factory=list)
    is_read_by_me: bool = False
    delivery_status: str = "sent"


class ChatMessagesReadRequest(BaseModel):
    message_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class ChatMessageUpdate(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


class ChatReactionCreate(BaseModel):
    emoji: str = Field(min_length=1, max_length=16)


class ChatTypingRequest(BaseModel):
    recipient_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    is_typing: bool


class ChatPinUpdate(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=36)
    pinned: bool


class ChatGroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    member_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)


class ChatGroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    member_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)


class ChatGroupMemberRead(BaseModel):
    id: uuid.UUID
    username: str
    nombre_completo: str | None = None
    department: str | None = None
    cargo: str | None = None
    photo_path: str | None = None
    role: str


class ChatGroupRead(BaseModel):
    id: uuid.UUID
    name: str
    created_by_id: uuid.UUID
    member_count: int
    is_admin: bool
    members: list[ChatGroupMemberRead] = Field(default_factory=list)
