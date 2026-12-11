import uuid
from datetime import datetime, timezone
from sqlalchemy import UniqueConstraint
from sqlmodel import SQLModel, Field


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ChatMessage(SQLModel, table=True):
    __tablename__ = "chat_message"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    content: str = Field(nullable=False, max_length=2000)
    sender_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, index=True)
    recipient_id: uuid.UUID | None = Field(default=None, foreign_key="user.id", nullable=True, index=True)
    group_id: uuid.UUID | None = Field(default=None, foreign_key="chat_group.id", nullable=True, index=True)
    message_type: str = Field(default="info", nullable=False, index=True)
    reference_title: str | None = Field(default=None, nullable=True)
    reference_url: str | None = Field(default=None, nullable=True)
    reply_to_id: uuid.UUID | None = Field(default=None, foreign_key="chat_message.id", nullable=True, index=True)
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False, index=True)
    edited_at: datetime | None = Field(default=None, nullable=True)
    deleted_at: datetime | None = Field(default=None, nullable=True)


class ChatGroup(SQLModel, table=True):
    __tablename__ = "chat_group"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(max_length=80, nullable=False, index=True)
    created_by_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, index=True)
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)
    updated_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)


class ChatGroupMember(SQLModel, table=True):
    __tablename__ = "chat_group_member"
    __table_args__ = (UniqueConstraint("group_id", "user_id", name="uq_chat_group_member_user"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    group_id: uuid.UUID = Field(foreign_key="chat_group.id", nullable=False, index=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, index=True)
    role: str = Field(default="member", max_length=16, nullable=False)
    joined_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)


class ChatMessageReceipt(SQLModel, table=True):
    __tablename__ = "chat_message_receipt"
    __table_args__ = (UniqueConstraint("message_id", "user_id", name="uq_chat_receipt_message_user"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    message_id: uuid.UUID = Field(foreign_key="chat_message.id", nullable=False, index=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, index=True)
    delivered_at: datetime | None = Field(default=None, nullable=True)
    read_at: datetime | None = Field(default=None, nullable=True)


class ChatMessageReaction(SQLModel, table=True):
    __tablename__ = "chat_message_reaction"
    __table_args__ = (UniqueConstraint("message_id", "user_id", name="uq_chat_reaction_message_user"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    message_id: uuid.UUID = Field(foreign_key="chat_message.id", nullable=False, index=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, index=True)
    emoji: str = Field(max_length=16, nullable=False)
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)


class ChatAttachment(SQLModel, table=True):
    __tablename__ = "chat_attachment"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    message_id: uuid.UUID = Field(foreign_key="chat_message.id", nullable=False, index=True)
    uploaded_by: uuid.UUID = Field(foreign_key="user.id", nullable=False, index=True)
    original_filename: str = Field(max_length=255, nullable=False)
    stored_filename: str = Field(max_length=80, unique=True, nullable=False)
    content_type: str = Field(max_length=120, nullable=False)
    file_size: int = Field(nullable=False)
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)


class ChatConversationPin(SQLModel, table=True):
    __tablename__ = "chat_conversation_pin"
    __table_args__ = (UniqueConstraint("user_id", "conversation_key", name="uq_chat_pin_user_conversation"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, index=True)
    conversation_key: str = Field(max_length=36, nullable=False, index=True)
    pinned_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)
