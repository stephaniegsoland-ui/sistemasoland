import asyncio
import json
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from fastapi.sse import EventSourceResponse
from pydantic import ValidationError
from sqlalchemy import or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.core.auth import current_active_user
from app.core.audit import add_audit_entry
from app.core.db import get_async_session
from app.core.notifications import (
    broadcast_notification,
    get_notification_queues,
    register_notification_queue,
    unregister_notification_queue,
)
from app.core.storage import media_dir, read_upload
from app.models.chat import (
    ChatAttachment,
    ChatConversationPin,
    ChatGroup,
    ChatGroupMember,
    ChatMessage,
    ChatMessageReaction,
    ChatMessageReceipt,
)
from app.models.notification import Notification
from app.models.user import User
from app.schemas.chat import (
    ChatAttachmentRead,
    ChatMessageCreate,
    ChatMessagePreview,
    ChatMessageRead,
    ChatMessagesReadRequest,
    ChatPinUpdate,
    ChatReactionCreate,
    ChatReactionRead,
    ChatMessageUpdate,
    ChatTypingRequest,
    ChatGroupCreate,
    ChatGroupRead,
    ChatGroupUpdate,
    ChatGroupMemberRead,
)

router = APIRouter()
CHAT_FILES_DIR = media_dir("chat")
CHAT_FILE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".pdf", ".webm", ".ogg", ".mp3", ".m4a"}
CHAT_FILE_CONTENT_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
    "application/pdf",
    "audio/webm",
    "audio/ogg",
    "audio/mpeg",
    "audio/mp4",
}
CHAT_FILE_MAX_BYTES = 8 * 1024 * 1024
CHAT_FILES_MAX_PER_MESSAGE = 5
CHAT_FILES_MAX_TOTAL_BYTES = 20 * 1024 * 1024
ALLOWED_REACTIONS = {"👍", "❤️", "😂", "😮", "😢", "👏", "🔥", "✅"}
MESSAGE_EDIT_WINDOW = timedelta(minutes=15)
MESSAGE_DELETE_WINDOW = timedelta(hours=1)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _can_view_message(message: ChatMessage, user_id: uuid.UUID) -> bool:
    return (
        message.group_id is None
        and (message.recipient_id is None or message.sender_id == user_id or message.recipient_id == user_id)
    )


def _group_conversation_key(group_id: uuid.UUID) -> str:
    return f"g{group_id.hex}"


def _group_id_from_conversation_key(value: str) -> uuid.UUID | None:
    if not value.startswith("g") or len(value) != 33:
        return None
    try:
        return uuid.UUID(hex=value[1:])
    except ValueError:
        return None


async def _can_view_message_for_user(
    session: AsyncSession,
    message: ChatMessage,
    user_id: uuid.UUID,
) -> bool:
    if message.group_id is None:
        return _can_view_message(message, user_id)
    result = await session.execute(
        select(ChatGroupMember.id).where(
            ChatGroupMember.group_id == message.group_id,
            ChatGroupMember.user_id == user_id,
        )
    )
    return result.scalar_one_or_none() is not None


async def _group_read(
    session: AsyncSession,
    group: ChatGroup,
    current_user_id: uuid.UUID,
) -> ChatGroupRead:
    result = await session.execute(
        select(ChatGroupMember, User)
        .join(User, User.id == ChatGroupMember.user_id)
        .where(ChatGroupMember.group_id == group.id, User.is_active.is_(True))
        .order_by(User.username.asc())
    )
    rows = result.all()
    members = [
        ChatGroupMemberRead(
            id=member.user_id,
            username=group_user.username,
            nombre_completo=group_user.nombre_completo,
            department=group_user.department,
            cargo=group_user.cargo,
            photo_path=group_user.photo_path,
            role=member.role,
        )
        for member, group_user in rows
    ]
    return ChatGroupRead(
        id=group.id,
        name=group.name,
        created_by_id=group.created_by_id,
        member_count=len(members),
        is_admin=any(
            member.user_id == current_user_id and member.role == "admin"
            for member, _ in rows
        ),
        members=members,
    )


def _valid_file_signature(extension: str, contents: bytes) -> bool:
    if extension in {".jpg", ".jpeg"}:
        return contents.startswith(b"\xff\xd8\xff")
    if extension == ".png":
        return contents.startswith(b"\x89PNG\r\n\x1a\n")
    if extension == ".gif":
        return contents.startswith((b"GIF87a", b"GIF89a"))
    if extension == ".webp":
        return len(contents) >= 12 and contents[:4] == b"RIFF" and contents[8:12] == b"WEBP"
    if extension == ".pdf":
        return contents.startswith(b"%PDF-")
    if extension == ".webm":
        return contents.startswith(b"\x1a\x45\xdf\xa3")
    if extension == ".ogg":
        return contents.startswith(b"OggS")
    if extension == ".mp3":
        return contents.startswith(b"ID3") or (
            len(contents) >= 2 and contents[0] == 0xFF and contents[1] & 0xE0 == 0xE0
        )
    if extension == ".m4a":
        return len(contents) >= 12 and contents[4:8] == b"ftyp"
    return False


def _attachment_read(attachment: ChatAttachment) -> ChatAttachmentRead:
    return ChatAttachmentRead(
        id=attachment.id,
        filename=attachment.original_filename,
        content_type=attachment.content_type,
        file_size=attachment.file_size,
        url=f"/api/chat/files/{attachment.id}",
    )


def _broadcast_chat_event(user_ids: set[uuid.UUID], payload: dict) -> None:
    event = {"event": "chat", **payload}
    for user_id in user_ids:
        broadcast_notification(user_id, event)


async def _message_recipients(
    session: AsyncSession,
    message: ChatMessage,
) -> set[uuid.UUID]:
    if message.group_id is not None:
        result = await session.execute(
            select(ChatGroupMember.user_id)
            .join(User, User.id == ChatGroupMember.user_id)
            .where(
                ChatGroupMember.group_id == message.group_id,
                ChatGroupMember.user_id != message.sender_id,
                User.is_active.is_(True),
            )
        )
        return set(result.scalars().all())
    if message.recipient_id is not None:
        recipient = await session.get(User, message.recipient_id)
        return {recipient.id} if recipient and recipient.is_active else set()

    result = await session.execute(
        select(User.id).where(User.is_active.is_(True), User.id != message.sender_id)
    )
    return set(result.scalars().all())


async def _serialize_messages(
    session: AsyncSession,
    messages: list[ChatMessage],
    current_user: User,
) -> list[ChatMessageRead]:
    if not messages:
        return []

    message_ids = [message.id for message in messages]
    reply_ids = {message.reply_to_id for message in messages if message.reply_to_id}
    related_ids = set(message_ids) | reply_ids

    attachments_result = await session.execute(
        select(ChatAttachment).where(ChatAttachment.message_id.in_(message_ids))
    )
    attachments: dict[uuid.UUID, list[ChatAttachment]] = defaultdict(list)
    for attachment in attachments_result.scalars().all():
        attachments[attachment.message_id].append(attachment)

    reactions_result = await session.execute(
        select(ChatMessageReaction).where(ChatMessageReaction.message_id.in_(message_ids))
    )
    reactions: dict[uuid.UUID, dict[str, list[uuid.UUID]]] = defaultdict(lambda: defaultdict(list))
    for reaction in reactions_result.scalars().all():
        reactions[reaction.message_id][reaction.emoji].append(reaction.user_id)

    receipts_result = await session.execute(
        select(ChatMessageReceipt).where(ChatMessageReceipt.message_id.in_(message_ids))
    )
    receipts: dict[uuid.UUID, list[ChatMessageReceipt]] = defaultdict(list)
    for receipt in receipts_result.scalars().all():
        receipts[receipt.message_id].append(receipt)

    related_result = await session.execute(
        select(ChatMessage).where(ChatMessage.id.in_(related_ids))
    )
    related_messages = {message.id: message for message in related_result.scalars().all()}
    user_ids = {
        message.sender_id
        for message in related_messages.values()
    }
    users_result = await session.execute(select(User).where(User.id.in_(list(user_ids)))) if user_ids else None
    usernames = {
        user.id: user.username
        for user in users_result.scalars().all()
    } if users_result else {}

    serialized: list[ChatMessageRead] = []
    for message in messages:
        message_receipts = receipts[message.id]
        delivered_count = sum(receipt.delivered_at is not None for receipt in message_receipts)
        read_count = sum(receipt.read_at is not None for receipt in message_receipts)
        delivery_status = "sent"
        if message.sender_id == current_user.id:
            if read_count:
                delivery_status = "read"
            elif delivered_count:
                delivery_status = "delivered"

        reply_message = related_messages.get(message.reply_to_id) if message.reply_to_id else None
        reply_preview = None
        if reply_message:
            reply_preview = ChatMessagePreview(
                id=reply_message.id,
                content="Mensaje eliminado" if reply_message.deleted_at else reply_message.content,
                sender_username=usernames.get(reply_message.sender_id),
            )

        reaction_items = [
            ChatReactionRead(
                emoji=emoji,
                count=len(user_list),
                reacted_by_me=current_user.id in user_list,
            )
            for emoji, user_list in reactions[message.id].items()
        ]
        serialized.append(
            ChatMessageRead(
                id=message.id,
                sender_id=message.sender_id,
                recipient_id=message.recipient_id,
                group_id=message.group_id,
                created_at=message.created_at,
                sender_username=usernames.get(message.sender_id),
                message_type=message.message_type or "info",
                reference_title=message.reference_title,
                reference_url=message.reference_url,
                reply_to_id=message.reply_to_id,
                reply_to=reply_preview,
                edited_at=message.edited_at,
                is_deleted=message.deleted_at is not None,
                attachments=[] if message.deleted_at else [_attachment_read(item) for item in attachments[message.id]],
                reactions=[] if message.deleted_at else reaction_items,
                content="Mensaje eliminado" if message.deleted_at else message.content,
                is_read_by_me=any(
                    receipt.user_id == current_user.id and receipt.read_at is not None
                    for receipt in message_receipts
                ),
                delivery_status=delivery_status,
            )
        )
    return serialized


@router.get("/stream")
async def stream_chat(
    request: Request,
    user: User = Depends(current_active_user),
):
    queue: asyncio.Queue = asyncio.Queue(maxsize=64)
    register_notification_queue(user.id, queue)

    async def event_generator():
        try:
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield "event: ping\ndata: {}\n\n"
                else:
                    if event.get("event") == "chat":
                        yield f"data: {json.dumps(event)}\n\n"
        finally:
            unregister_notification_queue(user.id, queue)

    return EventSourceResponse(event_generator())


@router.get("/", response_model=list[ChatMessageRead])
async def get_messages(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    memberships = await session.execute(
        select(ChatGroupMember.group_id).where(ChatGroupMember.user_id == user.id)
    )
    group_ids = list(memberships.scalars().all())
    visibility_filters = [
        ChatMessage.recipient_id.is_(None) & ChatMessage.group_id.is_(None),
        (ChatMessage.sender_id == user.id) & ChatMessage.group_id.is_(None),
        (ChatMessage.recipient_id == user.id) & ChatMessage.group_id.is_(None),
    ]
    if group_ids:
        visibility_filters.append(ChatMessage.group_id.in_(group_ids))
    query = select(ChatMessage).where(or_(*visibility_filters)).order_by(ChatMessage.created_at.asc())
    result = await session.execute(query)
    messages = list(result.scalars().all())
    if not messages:
        return []

    message_ids = [message.id for message in messages]
    receipts_result = await session.execute(
        select(ChatMessageReceipt).where(
            ChatMessageReceipt.user_id == user.id,
            ChatMessageReceipt.message_id.in_(message_ids),
        )
    )
    receipt_rows = list(receipts_result.scalars().all())
    message_by_id = {message.id: message for message in messages}
    delivered_message_ids: list[uuid.UUID] = []
    for receipt in receipt_rows:
        if receipt.delivered_at is None:
            receipt.delivered_at = _now()
            delivered_message_ids.append(receipt.message_id)
    if delivered_message_ids:
        await session.commit()

    for message_id in delivered_message_ids:
        message = message_by_id[message_id]
        if message.sender_id != user.id:
            _broadcast_chat_event(
                {message.sender_id},
                {"kind": "status", "message_id": str(message_id), "delivery_status": "delivered"},
            )

    return await _serialize_messages(session, messages, user)


@router.post("/", response_model=ChatMessageRead, status_code=status.HTTP_201_CREATED)
async def create_message(
    request: Request,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    uploads: list[StarletteUploadFile] = []
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        form = await request.form()
        raw_payload = {
            "content": form.get("content", ""),
            "message_type": form.get("message_type", "info"),
            "recipient_id": form.get("recipient_id") or None,
            "group_id": form.get("group_id") or None,
            "reference_title": form.get("reference_title") or None,
            "reference_url": form.get("reference_url") or None,
            "reply_to_id": form.get("reply_to_id") or None,
        }
        uploads = [
            item for item in form.getlist("files")
            if isinstance(item, StarletteUploadFile)
        ]
    elif request.headers.get("content-type", "").startswith("application/json"):
        raw_payload = await request.json()
    else:
        raise HTTPException(status_code=415, detail="El chat acepta JSON o archivos adjuntos.")

    try:
        payload = ChatMessageCreate.model_validate(raw_payload)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=error.errors()) from error

    content = payload.content.strip()
    if len(uploads) > CHAT_FILES_MAX_PER_MESSAGE:
        raise HTTPException(status_code=413, detail=f"Puedes adjuntar hasta {CHAT_FILES_MAX_PER_MESSAGE} archivos.")
    if not content and not uploads:
        raise HTTPException(status_code=400, detail="Escribe un mensaje o adjunta un archivo.")

    message_type = (payload.message_type or "info").strip().lower()
    allowed_types = {"info", "question", "report", "update", "alert"}
    if message_type not in allowed_types:
        message_type = "info"

    existing_user = await session.get(User, user.id)
    if existing_user is None:
        result = await session.execute(select(User).where(User.email == user.email))
        existing_user = result.scalar_one_or_none()
    if existing_user is None:
        session.add(user)
        await session.flush()
        existing_user = user

    recipient_id = payload.recipient_id
    group_id = payload.group_id
    if recipient_id is not None and group_id is not None:
        raise HTTPException(status_code=422, detail="El mensaje no puede ser directo y grupal a la vez.")
    recipient = None
    if recipient_id is not None:
        if recipient_id == existing_user.id:
            raise HTTPException(status_code=400, detail="No puedes enviarte un mensaje a ti mismo.")
        recipient = await session.get(User, recipient_id)
        if recipient is not None and not recipient.is_active:
            raise HTTPException(status_code=404, detail="El contacto no existe o está inactivo.")
        if recipient is None:
            raise HTTPException(status_code=404, detail="El contacto no existe o está inactivo.")

    if group_id is not None:
        group_membership = await session.execute(
            select(ChatGroupMember.id).where(
                ChatGroupMember.group_id == group_id,
                ChatGroupMember.user_id == existing_user.id,
            )
        )
        if group_membership.scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail="Grupo no encontrado.")

    reply_to = None
    if payload.reply_to_id:
        reply_to = await session.get(ChatMessage, payload.reply_to_id)
        if not reply_to or not await _can_view_message_for_user(session, reply_to, existing_user.id):
            raise HTTPException(status_code=404, detail="El mensaje al que respondes no existe.")
        if group_id is not None and reply_to.group_id != group_id:
            raise HTTPException(status_code=400, detail="La respuesta debe pertenecer a la conversación actual.")
        if group_id is None and recipient_id is None and (
            reply_to.group_id is not None or reply_to.recipient_id is not None
        ):
            raise HTTPException(status_code=400, detail="La respuesta debe pertenecer a la conversación actual.")
        if group_id is None and recipient_id is not None and (
            reply_to.group_id is not None
            or
            reply_to.recipient_id is None
            or {reply_to.sender_id, reply_to.recipient_id} != {existing_user.id, recipient_id}
        ):
            raise HTTPException(status_code=400, detail="La respuesta debe pertenecer a la conversación actual.")

    prepared_uploads: list[tuple[str, str, bytes]] = []
    total_bytes = 0
    for upload in uploads:
        original_filename = Path((upload.filename or "").replace("\\", "/")).name
        extension = Path(original_filename).suffix.lower()
        contents = await read_upload(
            upload,
            allowed_extensions=CHAT_FILE_EXTENSIONS,
            allowed_content_types=CHAT_FILE_CONTENT_TYPES,
            max_bytes=CHAT_FILE_MAX_BYTES,
        )
        total_bytes += len(contents)
        if total_bytes > CHAT_FILES_MAX_TOTAL_BYTES:
            raise HTTPException(status_code=413, detail="El tamaño total de los adjuntos no puede superar 20 MB.")
        if not _valid_file_signature(extension, contents):
            raise HTTPException(status_code=415, detail=f"El archivo {original_filename} no coincide con su formato.")
        content_type = (upload.content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
        prepared_uploads.append((original_filename, content_type, contents))

    message = ChatMessage(
        content=content or "Adjunto",
        sender_id=existing_user.id,
        recipient_id=recipient.id if recipient else recipient_id,
        group_id=group_id,
        message_type=message_type,
        reference_title=payload.reference_title.strip() if payload.reference_title else None,
        reference_url=payload.reference_url.strip() if payload.reference_url else None,
        reply_to_id=reply_to.id if reply_to else None,
    )
    session.add(message)
    await session.flush()

    saved_paths: list[Path] = []
    try:
        attachment_models: list[ChatAttachment] = []
        for original_filename, content_type, contents in prepared_uploads:
            extension = Path(original_filename).suffix.lower()
            stored_filename = f"{uuid.uuid4().hex}{extension}"
            destination = CHAT_FILES_DIR / stored_filename
            destination.write_bytes(contents)
            saved_paths.append(destination)
            attachment_models.append(
                ChatAttachment(
                    message_id=message.id,
                    uploaded_by=existing_user.id,
                    original_filename=original_filename,
                    stored_filename=stored_filename,
                    content_type=content_type,
                    file_size=len(contents),
                )
            )
        session.add_all(attachment_models)

        notification_targets: list[User] = [user]
        recipient_user_ids: set[uuid.UUID] = set()
        if group_id is not None:
            group_users_result = await session.execute(
                select(User)
                .join(ChatGroupMember, ChatGroupMember.user_id == User.id)
                .where(
                    ChatGroupMember.group_id == group_id,
                    User.is_active.is_(True),
                )
            )
            group_users = list(group_users_result.scalars().all())
            notification_targets.extend(group_users)
            recipient_user_ids.update(item.id for item in group_users if item.id != existing_user.id)
        elif recipient is not None:
            notification_targets.append(recipient)
            recipient_user_ids.add(recipient.id)
        elif recipient_id is None:
            result = await session.execute(
                select(User).where(User.is_active.is_(True), User.id != existing_user.id)
            )
            group_users = list(result.scalars().all())
            notification_targets.extend(group_users)
            recipient_user_ids.update(item.id for item in group_users)

        for recipient_user_id in recipient_user_ids:
            session.add(ChatMessageReceipt(message_id=message.id, user_id=recipient_user_id))

        notifications: list[tuple[uuid.UUID, Notification]] = []
        seen_user_ids: set[uuid.UUID] = set()
        preview = content or f"Adjunto: {prepared_uploads[0][0]}"
        if len(preview) > 90:
            preview = preview[:87] + "..."
        for target_user in notification_targets:
            if target_user.id in seen_user_ids:
                continue
            seen_user_ids.add(target_user.id)
            notification = Notification(
                user_id=str(target_user.id),
                title="Nuevo mensaje",
                message=f"{existing_user.username}: {preview}",
                type=message_type,
                is_read=False,
            )
            session.add(notification)
            await session.flush()
            notifications.append((target_user.id, notification))

        await session.commit()
        await session.refresh(message)
    except Exception:
        await session.rollback()
        for path in saved_paths:
            if path.exists():
                path.unlink()
        raise

    message_read = (await _serialize_messages(session, [message], existing_user))[0]
    for target_user_id, notification in notifications:
        broadcast_notification(
            target_user_id,
            {
                "id": str(notification.id),
                "user_id": str(notification.user_id),
                "title": notification.title,
                "message": notification.message,
                "type": notification.type,
                "read": notification.read,
                "created_at": notification.created_at.isoformat(),
            },
        )

    event_targets = recipient_user_ids | {existing_user.id, user.id}
    _broadcast_chat_event(
        event_targets,
        {"kind": "message", "data": message_read.model_dump(mode="json")},
    )
    return message_read


@router.get("/users")
async def list_chat_users(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    result = await session.execute(
        select(User).where(User.is_active.is_(True), User.id != user.id).order_by(User.username.asc())
    )
    return [
        {
            "id": str(item.id),
            "username": item.username,
            "nombre_completo": item.nombre_completo,
            "department": item.department,
            "cargo": item.cargo,
            "photo_path": item.photo_path,
            "is_online": bool(get_notification_queues(item.id)),
        }
        for item in result.scalars().all()
    ]


@router.get("/groups", response_model=list[ChatGroupRead])
async def list_chat_groups(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    memberships = await session.execute(
        select(ChatGroupMember.group_id).where(ChatGroupMember.user_id == user.id)
    )
    group_ids = list(memberships.scalars().all())
    if not group_ids:
        return []
    result = await session.execute(
        select(ChatGroup).where(ChatGroup.id.in_(group_ids)).order_by(ChatGroup.updated_at.desc())
    )
    return [
        await _group_read(session, group, user.id)
        for group in result.scalars().all()
    ]


@router.post("/groups", response_model=ChatGroupRead, status_code=status.HTTP_201_CREATED)
async def create_chat_group(
    payload: ChatGroupCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="El nombre del grupo no puede estar vacío.")
    member_ids = list(dict.fromkeys(payload.member_ids))
    member_ids = [member_id for member_id in member_ids if member_id != user.id]
    if len(member_ids) > 99:
        raise HTTPException(status_code=422, detail="Un grupo puede tener hasta 100 integrantes.")
    active_users = (
        await session.execute(
            select(User).where(User.id.in_(member_ids), User.is_active.is_(True))
        )
    ).scalars().all() if member_ids else []
    if len(active_users) != len(member_ids):
        raise HTTPException(status_code=404, detail="Uno o más integrantes no existen o están inactivos.")

    group = ChatGroup(name=name, created_by_id=user.id)
    session.add(group)
    await session.flush()
    session.add(ChatGroupMember(group_id=group.id, user_id=user.id, role="admin"))
    session.add_all(
        ChatGroupMember(group_id=group.id, user_id=member.id, role="member")
        for member in active_users
    )
    add_audit_entry(
        session,
        actor=user,
        action="chat.group.created",
        entity_type="chat_group",
        entity_id=str(group.id),
        details={"member_count": len(active_users) + 1},
    )
    await session.commit()
    await session.refresh(group)
    _broadcast_chat_event(
        {user.id, *(member.id for member in active_users)},
        {"kind": "group_updated", "group_id": str(group.id)},
    )
    return await _group_read(session, group, user.id)


@router.patch("/groups/{group_id}", response_model=ChatGroupRead)
async def update_chat_group(
    group_id: uuid.UUID,
    payload: ChatGroupUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    group = await session.get(ChatGroup, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Grupo no encontrado.")
    membership_result = await session.execute(
        select(ChatGroupMember).where(
            ChatGroupMember.group_id == group.id,
            ChatGroupMember.user_id == user.id,
        )
    )
    actor_membership = membership_result.scalar_one_or_none()
    if actor_membership is None:
        raise HTTPException(status_code=404, detail="Grupo no encontrado.")
    if actor_membership.role != "admin":
        raise HTTPException(status_code=403, detail="Solo los administradores del grupo pueden modificarlo.")
    if payload.name is None and payload.member_ids is None:
        raise HTTPException(status_code=422, detail="Indica un nombre o la lista de integrantes.")

    old_member_ids_result = await session.execute(
        select(ChatGroupMember.user_id).where(ChatGroupMember.group_id == group.id)
    )
    old_member_ids = set(old_member_ids_result.scalars().all())
    desired_member_ids = set(old_member_ids)
    if payload.member_ids is not None:
        desired_member_ids = set(payload.member_ids)
        desired_member_ids.update({user.id, group.created_by_id})
        if len(desired_member_ids) > 100:
            raise HTTPException(status_code=422, detail="Un grupo puede tener hasta 100 integrantes.")
        active_users_result = await session.execute(
            select(User.id).where(User.id.in_(desired_member_ids), User.is_active.is_(True))
        )
        active_ids = set(active_users_result.scalars().all())
        if active_ids != desired_member_ids:
            raise HTTPException(status_code=404, detail="Uno o más integrantes no existen o están inactivos.")

        existing_result = await session.execute(
            select(ChatGroupMember).where(ChatGroupMember.group_id == group.id)
        )
        existing_members = list(existing_result.scalars().all())
        existing_by_user = {member.user_id: member for member in existing_members}
        for member in existing_members:
            if member.user_id not in desired_member_ids:
                await session.delete(member)
        for member_id in desired_member_ids - set(existing_by_user):
            session.add(ChatGroupMember(
                group_id=group.id,
                user_id=member_id,
                role="admin" if member_id == group.created_by_id else "member",
            ))

    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="El nombre del grupo no puede estar vacío.")
        group.name = name
    group.updated_at = _now()
    session.add(group)
    add_audit_entry(
        session,
        actor=user,
        action="chat.group.updated",
        entity_type="chat_group",
        entity_id=str(group.id),
        details={
            "name_changed": payload.name is not None,
            "members_changed": payload.member_ids is not None,
        },
    )
    await session.commit()
    await session.refresh(group)
    _broadcast_chat_event(
        old_member_ids | desired_member_ids,
        {"kind": "group_updated", "group_id": str(group.id)},
    )
    return await _group_read(session, group, user.id)


@router.patch("/messages/{message_id}", response_model=ChatMessageRead)
async def edit_message(
    message_id: uuid.UUID,
    payload: ChatMessageUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    message = await session.get(ChatMessage, message_id)
    if message is None or not await _can_view_message_for_user(session, message, user.id):
        raise HTTPException(status_code=404, detail="Mensaje no encontrado.")
    if message.sender_id != user.id:
        raise HTTPException(status_code=403, detail="Solo puedes editar tus propios mensajes.")
    if message.deleted_at is not None:
        raise HTTPException(status_code=409, detail="El mensaje ya fue eliminado.")
    if _now() - message.created_at > MESSAGE_EDIT_WINDOW:
        raise HTTPException(status_code=409, detail="Solo puedes editar mensajes durante los primeros 15 minutos.")
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=422, detail="El mensaje no puede quedar vacío.")

    message.content = content
    message.edited_at = _now()
    add_audit_entry(
        session,
        actor=user,
        action="chat.message.edited",
        entity_type="chat_message",
        entity_id=str(message.id),
    )
    await session.commit()
    updated = (await _serialize_messages(session, [message], user))[0]
    recipients = await _message_recipients(session, message)
    _broadcast_chat_event(
        recipients | {user.id},
        {"kind": "message_updated", "data": updated.model_dump(mode="json")},
    )
    return updated


@router.delete("/messages/{message_id}", response_model=ChatMessageRead)
async def delete_message(
    message_id: uuid.UUID,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    message = await session.get(ChatMessage, message_id)
    if message is None or not await _can_view_message_for_user(session, message, user.id):
        raise HTTPException(status_code=404, detail="Mensaje no encontrado.")
    if message.sender_id != user.id:
        raise HTTPException(status_code=403, detail="Solo puedes eliminar tus propios mensajes.")
    if message.deleted_at is not None:
        return (await _serialize_messages(session, [message], user))[0]
    if _now() - message.created_at > MESSAGE_DELETE_WINDOW:
        raise HTTPException(status_code=409, detail="Solo puedes eliminar mensajes durante la primera hora.")

    message.content = ""
    message.reference_title = None
    message.reference_url = None
    message.deleted_at = _now()
    add_audit_entry(
        session,
        actor=user,
        action="chat.message.deleted",
        entity_type="chat_message",
        entity_id=str(message.id),
    )
    await session.commit()
    deleted = (await _serialize_messages(session, [message], user))[0]
    recipients = await _message_recipients(session, message)
    _broadcast_chat_event(
        recipients | {user.id},
        {"kind": "message_deleted", "data": deleted.model_dump(mode="json")},
    )
    return deleted


@router.post("/typing")
async def update_typing_status(
    payload: ChatTypingRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    if payload.group_id is not None and payload.recipient_id is not None:
        raise HTTPException(status_code=422, detail="El estado no puede ser directo y grupal a la vez.")
    if payload.group_id is not None:
        membership = await session.execute(
            select(ChatGroupMember.id).where(
                ChatGroupMember.group_id == payload.group_id,
                ChatGroupMember.user_id == user.id,
            )
        )
        if membership.scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail="Grupo no encontrado.")
        group_members = await session.execute(
            select(ChatGroupMember.user_id)
            .join(User, User.id == ChatGroupMember.user_id)
            .where(
                ChatGroupMember.group_id == payload.group_id,
                ChatGroupMember.user_id != user.id,
                User.is_active.is_(True),
            )
        )
        recipients = set(group_members.scalars().all())
        conversation_id = _group_conversation_key(payload.group_id)
    elif payload.recipient_id is not None:
        if payload.recipient_id == user.id:
            raise HTTPException(status_code=400, detail="No puedes enviar presencia a tu propio usuario.")
        recipient = await session.get(User, payload.recipient_id)
        if recipient is None or not recipient.is_active:
            raise HTTPException(status_code=404, detail="Conversación no encontrada.")
        recipients = {recipient.id}
        conversation_id = str(user.id)
    else:
        result = await session.execute(
            select(User.id).where(User.is_active.is_(True), User.id != user.id)
        )
        recipients = set(result.scalars().all())
        conversation_id = "group"

    _broadcast_chat_event(
        recipients,
        {
            "kind": "typing",
            "conversation_id": conversation_id,
            "sender_id": str(user.id),
            "sender_username": user.nombre_completo or user.username,
            "is_typing": payload.is_typing,
        },
    )
    return {"ok": True}


@router.get("/unread")
async def get_unread_counts(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    result = await session.execute(
        select(ChatMessageReceipt, ChatMessage)
        .join(ChatMessage, ChatMessage.id == ChatMessageReceipt.message_id)
        .where(
            ChatMessageReceipt.user_id == user.id,
            ChatMessageReceipt.read_at.is_(None),
        )
    )
    group_count = 0
    user_counts: dict[str, int] = defaultdict(int)
    for _, message in result.all():
        if message.group_id is not None:
            user_counts[_group_conversation_key(message.group_id)] += 1
        elif message.recipient_id is None:
            group_count += 1
        else:
            conversation_id = message.sender_id if message.sender_id != user.id else message.recipient_id
            user_counts[str(conversation_id)] += 1
    return {"group": group_count, "users": dict(user_counts)}


@router.post("/read")
async def mark_messages_read(
    payload: ChatMessagesReadRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    memberships = await session.execute(
        select(ChatGroupMember.group_id).where(ChatGroupMember.user_id == user.id)
    )
    group_ids = list(memberships.scalars().all())
    visibility_filters = [
        ChatMessage.recipient_id.is_(None) & ChatMessage.group_id.is_(None),
        (ChatMessage.sender_id == user.id) & ChatMessage.group_id.is_(None),
        (ChatMessage.recipient_id == user.id) & ChatMessage.group_id.is_(None),
    ]
    if group_ids:
        visibility_filters.append(ChatMessage.group_id.in_(group_ids))
    result = await session.execute(
        select(ChatMessage).where(
            ChatMessage.id.in_(payload.message_ids),
            or_(*visibility_filters),
        )
    )
    messages = list(result.scalars().all())
    message_by_id = {message.id: message for message in messages}
    receipt_result = await session.execute(
        select(ChatMessageReceipt).where(
            ChatMessageReceipt.user_id == user.id,
            ChatMessageReceipt.message_id.in_(list(message_by_id)),
        )
    )
    now = _now()
    updated_ids: list[uuid.UUID] = []
    for receipt in receipt_result.scalars().all():
        if receipt.read_at is None:
            receipt.read_at = now
            updated_ids.append(receipt.message_id)

    if updated_ids:
        await session.commit()
        for message_id in updated_ids:
            message = message_by_id[message_id]
            if message.sender_id != user.id:
                _broadcast_chat_event(
                    {message.sender_id},
                    {"kind": "status", "message_id": str(message_id), "delivery_status": "read"},
                )
    return {"read_message_ids": [str(message_id) for message_id in updated_ids]}


@router.get("/search", response_model=list[ChatMessageRead])
async def search_messages(
    q: str = Query(min_length=1, max_length=100),
    conversation_id: str = Query(default="group", max_length=36),
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    query = select(ChatMessage).where(
        ChatMessage.deleted_at.is_(None),
        ChatMessage.content.contains(q.strip(), autoescape=True),
    )
    if conversation_id == "group":
        query = query.where(
            ChatMessage.recipient_id.is_(None),
            ChatMessage.group_id.is_(None),
        )
    elif (group_id := _group_id_from_conversation_key(conversation_id)) is not None:
        membership = await session.execute(
            select(ChatGroupMember.id).where(
                ChatGroupMember.group_id == group_id,
                ChatGroupMember.user_id == user.id,
            )
        )
        if membership.scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail="Grupo no encontrado.")
        query = query.where(ChatMessage.group_id == group_id)
    else:
        try:
            other_user_id = uuid.UUID(conversation_id)
        except ValueError as error:
            raise HTTPException(status_code=400, detail="Conversación no válida.") from error
        query = query.where(
            ChatMessage.group_id.is_(None),
            or_(
                (ChatMessage.sender_id == user.id) & (ChatMessage.recipient_id == other_user_id),
                (ChatMessage.sender_id == other_user_id) & (ChatMessage.recipient_id == user.id),
            )
        )
    result = await session.execute(query.order_by(ChatMessage.created_at.desc()).limit(limit))
    messages = list(result.scalars().all())
    messages.reverse()
    return await _serialize_messages(session, messages, user)


@router.get("/pins")
async def get_pinned_conversations(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    result = await session.execute(
        select(ChatConversationPin.conversation_key)
        .where(ChatConversationPin.user_id == user.id)
        .order_by(ChatConversationPin.pinned_at.asc())
    )
    return {"conversation_ids": list(result.scalars().all())}


@router.post("/pins")
async def update_pinned_conversation(
    payload: ChatPinUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    conversation_key = payload.conversation_id
    if conversation_key != "group":
        group_id = _group_id_from_conversation_key(conversation_key)
        if group_id is not None:
            membership = await session.execute(
                select(ChatGroupMember.id).where(
                    ChatGroupMember.group_id == group_id,
                    ChatGroupMember.user_id == user.id,
                )
            )
            if membership.scalar_one_or_none() is None:
                raise HTTPException(status_code=404, detail="Conversación no encontrada.")
        else:
            try:
                conversation_user_id = uuid.UUID(conversation_key)
            except ValueError as error:
                raise HTTPException(status_code=400, detail="Conversación no válida.") from error
            if conversation_user_id == user.id or await session.get(User, conversation_user_id) is None:
                raise HTTPException(status_code=404, detail="Conversación no encontrada.")

    result = await session.execute(
        select(ChatConversationPin).where(
            ChatConversationPin.user_id == user.id,
            ChatConversationPin.conversation_key == conversation_key,
        )
    )
    pin = result.scalar_one_or_none()
    if payload.pinned and pin is None:
        session.add(ChatConversationPin(user_id=user.id, conversation_key=conversation_key))
    elif not payload.pinned and pin is not None:
        await session.delete(pin)
    await session.commit()
    return {"conversation_id": conversation_key, "pinned": payload.pinned}


@router.post("/messages/{message_id}/reactions", response_model=list[ChatReactionRead])
async def toggle_message_reaction(
    message_id: uuid.UUID,
    payload: ChatReactionCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    if payload.emoji not in ALLOWED_REACTIONS:
        raise HTTPException(status_code=422, detail="Esta reacción no está disponible.")
    message = await session.get(ChatMessage, message_id)
    if message is None or not await _can_view_message_for_user(session, message, user.id):
        raise HTTPException(status_code=404, detail="Mensaje no encontrado.")
    if message.deleted_at is not None:
        raise HTTPException(status_code=409, detail="No puedes reaccionar a un mensaje eliminado.")

    result = await session.execute(
        select(ChatMessageReaction).where(
            ChatMessageReaction.message_id == message_id,
            ChatMessageReaction.user_id == user.id,
        )
    )
    existing = result.scalar_one_or_none()
    if existing and existing.emoji == payload.emoji:
        await session.delete(existing)
    elif existing:
        existing.emoji = payload.emoji
        existing.created_at = _now()
    else:
        session.add(ChatMessageReaction(message_id=message_id, user_id=user.id, emoji=payload.emoji))
    await session.commit()

    reactions_result = await session.execute(
        select(ChatMessageReaction).where(ChatMessageReaction.message_id == message_id)
    )
    grouped: dict[str, list[uuid.UUID]] = defaultdict(list)
    for reaction in reactions_result.scalars().all():
        grouped[reaction.emoji].append(reaction.user_id)
    reactions = [
        ChatReactionRead(emoji=emoji, count=len(users), reacted_by_me=user.id in users)
        for emoji, users in grouped.items()
    ]
    recipients = await _message_recipients(session, message)
    _broadcast_chat_event(
        recipients | {message.sender_id},
        {"kind": "reaction", "message_id": str(message.id), "reactions": [item.model_dump(mode="json") for item in reactions]},
    )
    return reactions


@router.get("/files/{attachment_id}")
async def get_chat_attachment(
    attachment_id: uuid.UUID,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    attachment = await session.get(ChatAttachment, attachment_id)
    if attachment is None:
        raise HTTPException(status_code=404, detail="Archivo no encontrado.")
    message = await session.get(ChatMessage, attachment.message_id)
    if (
        message is None
        or message.deleted_at is not None
        or not await _can_view_message_for_user(session, message, user.id)
    ):
        raise HTTPException(status_code=404, detail="Archivo no encontrado.")
    path = (CHAT_FILES_DIR / attachment.stored_filename).resolve()
    if path.parent != CHAT_FILES_DIR.resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail="Archivo no encontrado.")
    safe_filename = attachment.original_filename.replace('"', "_")
    return FileResponse(
        path,
        media_type=attachment.content_type,
        headers={"Content-Disposition": f'inline; filename="{safe_filename}"'},
    )
