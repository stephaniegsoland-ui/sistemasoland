import asyncio
import os
import base64
import logging
from pathlib import Path
from urllib.parse import urlparse, urlunparse

from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import SQLModel
from fastapi import Depends
from fastapi_users.db import SQLAlchemyUserDatabase

from app.models.user import User
from app.core.storage import media_dir

logger = logging.getLogger(__name__)
TRANSIENT_MYSQL_ERROR_CODES = {1040, 2002, 2003, 2006, 2013, 2055}


def resolve_database_url(raw_url: str | None = None) -> str:
    configured_url = raw_url or os.getenv("DB_URL")
    if not configured_url:
        raise ValueError("DB_URL is not configured")

    parsed = urlparse(configured_url)
    local_host = parsed.hostname in {"localhost", "127.0.0.1", "::1", None}
    environment = os.getenv("APP_ENV", "development").lower()
    default_sqlite_fallback = "true" if local_host and environment not in {"production", "prod"} else "false"
    use_sqlite_fallback = os.getenv("USE_SQLITE_FALLBACK", default_sqlite_fallback).lower() in {"1", "true", "yes", "on"}
    if use_sqlite_fallback:
        sqlite_path = Path(__file__).resolve().parent.parent / "soland.db"
        return f"sqlite+aiosqlite:///{sqlite_path.as_posix()}"

    normalized = configured_url.replace("mysql+mysqldb://", "mysql+aiomysql://")
    normalized = normalized.replace("mysql+pymysql://", "mysql+aiomysql://")
    if normalized.startswith("mysql://"):
        normalized = normalized.replace("mysql://", "mysql+aiomysql://", 1)
    parsed = urlparse(normalized)
    if parsed.scheme.startswith("mysql") and parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        netloc = parsed.netloc
        if parsed.hostname == "localhost":
            netloc = netloc.replace("localhost", "127.0.0.1", 1)
        elif parsed.hostname == "::1":
            netloc = netloc.replace("::1", "127.0.0.1", 1)
        parsed = parsed._replace(netloc=netloc)
        normalized = urlunparse(parsed)
    return normalized

STATIC_USERS_DIR = media_dir("users")

load_dotenv()


def normalize_database_url(raw_url: str | None) -> str:
    if not raw_url:
        raise ValueError("DB_URL is not configured")

    normalized = raw_url.replace("mysql+mysqldb://", "mysql+aiomysql://")
    normalized = normalized.replace("mysql+pymysql://", "mysql+aiomysql://")
    if normalized.startswith("mysql://"):
        normalized = normalized.replace("mysql://", "mysql+aiomysql://", 1)
    parsed = urlparse(normalized)
    if parsed.scheme.startswith("mysql") and parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        netloc = parsed.netloc
        if parsed.hostname == "localhost":
            netloc = netloc.replace("localhost", "127.0.0.1", 1)
        elif parsed.hostname == "::1":
            netloc = netloc.replace("::1", "127.0.0.1", 1)
        parsed = parsed._replace(netloc=netloc)
        normalized = urlunparse(parsed)
    return normalized


DATABASE_URL = resolve_database_url(os.getenv("DB_URL"))

engine_options = {"echo": False, "pool_pre_ping": True}
if DATABASE_URL.startswith("mysql"):
    engine_options.update(
        pool_recycle=1800,
        connect_args={"connect_timeout": 10},
    )
engine = create_async_engine(DATABASE_URL, **engine_options)


async def get_async_session():
    async_session_maker = sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    async with async_session_maker() as session:
        yield session


async def get_user_db(session: AsyncSession = Depends(get_async_session)):
    yield SQLAlchemyUserDatabase(session, User)


async def repair_legacy_user_photos():
    async_session_maker = sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    async with async_session_maker() as session:
        stmt = text("SELECT id, photo_data FROM `user` WHERE photo_data IS NOT NULL")
        result = await session.execute(stmt)
        rows = result.all()
        repaired = 0
        for row in rows:
            user_id, photo_data = row
            if not photo_data:
                continue
            if photo_data.startswith("data:"):
                try:
                    _, encoded = photo_data.split(",", 1)
                except ValueError:
                    continue
            else:
                encoded = photo_data
            try:
                data = base64.b64decode(encoded)
            except Exception:
                continue
            filename = f"{user_id}.png"
            target = STATIC_USERS_DIR / filename
            try:
                target.write_bytes(data)
            except Exception:
                continue
            await session.execute(
                text(
                    "UPDATE `user` SET photo_path = :photo_path, photo_data = NULL WHERE id = :user_id"
                ),
                {"photo_path": f"/static/users/{filename}", "user_id": user_id},
            )
            repaired += 1
        await session.commit()
        print(f"Repaired {repaired} legacy user photos.")


def _mysql_error_code(error: BaseException) -> int | None:
    current: BaseException | None = error
    while current is not None:
        original = getattr(current, "orig", None)
        error_args = getattr(original, "args", ())
        if error_args:
            try:
                return int(error_args[0])
            except (TypeError, ValueError):
                pass
        current = current.__cause__
    return None


async def create_db_and_tables():
    max_attempts = 4
    for attempt in range(1, max_attempts + 1):
        try:
            await _create_db_and_tables_once()
            return
        except RuntimeError as exc:
            cause = exc.__cause__ or exc
            error_code = _mysql_error_code(cause)
            retryable = isinstance(cause, (InterfaceError, OperationalError)) and (
                error_code is None or error_code in TRANSIENT_MYSQL_ERROR_CODES
            )
            if not retryable or attempt == max_attempts:
                logger.error(
                    "Database initialization failed (cause=%s, MySQL error=%s).",
                    type(cause).__name__,
                    error_code,
                )
                raise

            delay = 2 ** attempt
            logger.warning(
                "Transient database connection failure (MySQL error %s); "
                "retrying startup in %s seconds (attempt %s/%s).",
                error_code,
                delay,
                attempt,
                max_attempts,
            )
            await asyncio.sleep(delay)


async def _create_db_and_tables_once():
    try:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

            if str(engine.url).startswith("sqlite"):
                result = await conn.execute(text('PRAGMA table_info("user")'))
                existing_user_columns = {row[1] for row in result.fetchall()}
                sqlite_user_columns = {
                    "department": "VARCHAR(255)",
                    "nombre_completo": "VARCHAR(255)",
                    "cedula": "VARCHAR(32) NULL",
                    "cargo": "VARCHAR(255)",
                    "hoja_vida": "TEXT",
                    "photo_data": "TEXT",
                    "photo_path": "VARCHAR(255)",
                    "permissions": "JSON",
                    "avatar_config": "JSON",
                    "settings": "JSON",
                    "mfa_secret_encrypted": "VARCHAR(255) NULL",
                    "mfa_pending_secret_encrypted": "VARCHAR(255) NULL",
                    "mfa_recovery_codes": "JSON NULL",
                    "mfa_enabled": "BOOLEAN NOT NULL DEFAULT 0",
                    "session_version": "INTEGER NOT NULL DEFAULT 0",
                    "last_login_at": "DATETIME NULL",
                }
                for column, column_type in sqlite_user_columns.items():
                    if column not in existing_user_columns:
                        await conn.exec_driver_sql(
                            f'ALTER TABLE "user" ADD COLUMN "{column}" {column_type}'
                        )
                result = await conn.execute(text('PRAGMA table_info("inventary")'))
                inventory_columns = {row[1] for row in result.fetchall()}
                if "minimum_quantity" not in inventory_columns:
                    await conn.exec_driver_sql(
                        'ALTER TABLE "inventary" ADD COLUMN "minimum_quantity" INTEGER NOT NULL DEFAULT 5'
                    )
                result = await conn.execute(text('PRAGMA table_info("vehicles")'))
                vehicle_columns = {row[1] for row in result.fetchall()}
                for column, column_type in {
                    "service_interval_km": "INTEGER NULL",
                    "last_service_km": "INTEGER NULL",
                }.items():
                    if column not in vehicle_columns:
                        await conn.exec_driver_sql(
                            f'ALTER TABLE "vehicles" ADD COLUMN "{column}" {column_type}'
                        )
                result = await conn.execute(text('PRAGMA table_info("scanned_documents")'))
                existing_document_columns = {row[1] for row in result.fetchall()}
                sqlite_document_columns = {
                    "document_type": "VARCHAR(255) NULL",
                    "information": "TEXT NULL",
                }
                for column, column_type in sqlite_document_columns.items():
                    if column not in existing_document_columns:
                        await conn.exec_driver_sql(
                            f'ALTER TABLE "scanned_documents" ADD COLUMN "{column}" {column_type}'
                        )
                result = await conn.execute(text('PRAGMA table_info("system_settings")'))
                existing_settings_columns = {row[1] for row in result.fetchall()}
                sqlite_settings_columns = {
                    "ocr_language": "VARCHAR(8) NOT NULL DEFAULT 'auto'",
                    "max_document_upload_mb": "INTEGER NOT NULL DEFAULT 15",
                }
                for column, column_type in sqlite_settings_columns.items():
                    if column not in existing_settings_columns:
                        await conn.exec_driver_sql(
                            f'ALTER TABLE "system_settings" ADD COLUMN "{column}" {column_type}'
                        )
                result = await conn.execute(text('PRAGMA table_info("chat_message")'))
                chat_columns = {row[1] for row in result.fetchall()}
                if chat_columns:
                    for column in ("reply_to_id", "edited_at", "deleted_at", "group_id"):
                        if column not in chat_columns:
                            column_type = (
                                "CHAR(32) NULL"
                                if column in {"reply_to_id", "group_id"}
                                else "DATETIME NULL"
                            )
                            await conn.exec_driver_sql(
                                f'ALTER TABLE "chat_message" ADD COLUMN "{column}" {column_type}'
                            )
                return

            async def table_exists(table_name: str) -> bool:
                query = text(
                    "SELECT COUNT(*) FROM information_schema.tables "
                    "WHERE table_schema = DATABASE() AND table_name = :table"
                )
                result = await conn.execute(query, {"table": table_name})
                return result.scalar_one() > 0

            async def rename_legacy_chat_table():
                legacy_names = ["chatmessage", "chat_message"]
                existing = [name for name in legacy_names if await table_exists(name)]
                if "chat_message" in existing:
                    return
                if "chatmessage" in existing:
                    try:
                        await conn.exec_driver_sql("ALTER TABLE chatmessage RENAME TO chat_message")
                    except Exception:
                        pass

            await rename_legacy_chat_table()

            async def column_exists(table_name: str, column_name: str) -> bool:
                query = text(
                    "SELECT COUNT(*) FROM information_schema.columns "
                    "WHERE table_schema = DATABASE() AND table_name = :table AND column_name = :column"
                )
                result = await conn.execute(query, {"table": table_name, "column": column_name})
                value = result.scalar_one()
                return value > 0

            async def column_info(table_name: str, column_name: str):
                query = text(
                    "SELECT IS_NULLABLE, COLUMN_DEFAULT FROM information_schema.columns "
                    "WHERE table_schema = DATABASE() AND table_name = :table AND column_name = :column"
                )
                result = await conn.execute(query, {"table": table_name, "column": column_name})
                return result.one_or_none()

            needed_columns = {
                "procura": {
                    "items": "JSON NOT NULL",
                    "use": "VARCHAR(255) NULL",
                    "requester_id": "VARCHAR(36) NULL",
                    "requester_name": "VARCHAR(255) NULL",
                    "requester_department": "VARCHAR(255) NULL",
                    "status": "VARCHAR(50) NOT NULL DEFAULT 'pending'",
                    "notes": "TEXT NULL",
                    "total_cost": "FLOAT NOT NULL DEFAULT 0.0",
                    "requested_at": "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP",
                    "updated_at": "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP",
                    "attribute": "JSON NOT NULL",
                },
                "notification": {
                    "id": "CHAR(32) NOT NULL",
                    "user_id": "VARCHAR(36) NOT NULL",
                    "title": "VARCHAR(255) NOT NULL",
                    "message": "VARCHAR(255) NOT NULL",
                    "payload": "VARCHAR(255) NULL",
                    "type": "VARCHAR(255) NOT NULL DEFAULT 'info'",
                    "is_read": "TINYINT(1) NOT NULL DEFAULT 0",
                    "created_at": "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP",
                },
                "user": {
                    "department": "VARCHAR(255) NULL",
                    "nombre_completo": "VARCHAR(255) NULL",
                    "cedula": "VARCHAR(32) NULL",
                    "cargo": "VARCHAR(255) NULL",
                    "hoja_vida": "TEXT NULL",
                    "photo_data": "LONGTEXT NULL",
                    "photo_path": "VARCHAR(255) NULL",
                    "permissions": "JSON NULL",
                    "avatar_config": "JSON NULL",
                    "settings": "JSON NULL",
                    "mfa_secret_encrypted": "VARCHAR(255) NULL",
                    "mfa_pending_secret_encrypted": "VARCHAR(255) NULL",
                    "mfa_recovery_codes": "JSON NULL",
                    "mfa_enabled": "TINYINT(1) NOT NULL DEFAULT 0",
                    "session_version": "INT NOT NULL DEFAULT 0",
                    "last_login_at": "DATETIME NULL",
                },
                "vehicle_inspection": {
                    "report": "TEXT NOT NULL",
                    "notes": "TEXT NULL",
                    "before_images": "JSON NULL",
                    "after_images": "JSON NULL",
                    "fuel_level": "VARCHAR(255) NULL",
                    "tire_condition": "VARCHAR(255) NULL",
                    "summary_tags": "JSON NULL",
                    "pdf_file": "VARCHAR(255) NULL",
                },
                "inventary": {
                    "minimum_quantity": "INT NOT NULL DEFAULT 5",
                },
                "vehicles": {
                    "service_interval_km": "INT NULL",
                    "last_service_km": "INT NULL",
                },
                "security_epp_report": {
                    "summary": "TEXT NOT NULL",
                    "recommendations": "TEXT NULL",
                    "thumbnail_path": "VARCHAR(255) NULL",
                    "access_decision": "VARCHAR(16) NULL",
                    "decision_by_user_id": "CHAR(32) NULL",
                    "decision_by_username": "VARCHAR(255) NULL",
                    "decision_at": "DATETIME NULL",
                },
                "safety_permit": {
                    "extracted_text": "TEXT NOT NULL",
                },
                "scanned_documents": {
                    "document_type": "VARCHAR(255) NULL",
                    "information": "TEXT NULL",
                },
                "system_settings": {
                    "ocr_language": "VARCHAR(8) NOT NULL DEFAULT 'auto'",
                    "max_document_upload_mb": "INT NOT NULL DEFAULT 15",
                },
                "chat_message": {
                    "recipient_id": "CHAR(32) NULL",
                    "message_type": "VARCHAR(50) NOT NULL DEFAULT 'info'",
                    "reference_title": "VARCHAR(255) NULL",
                    "reference_url": "VARCHAR(500) NULL",
                    "reply_to_id": "CHAR(32) NULL",
                    "edited_at": "DATETIME NULL",
                    "deleted_at": "DATETIME NULL",
                    "group_id": "CHAR(32) NULL",
                },
                "invoice_retentions": {
                    "taxable_base": "FLOAT NOT NULL DEFAULT 0.0",
                    "iva_amount": "FLOAT NOT NULL DEFAULT 0.0",
                },
            }

            for table, columns in needed_columns.items():
                for column, ddl_type in columns.items():
                    if not await column_exists(table, column):
                        try:
                            await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}")
                        except Exception:
                            pass
                    elif table == "vehicle_inspection" and column == "notes":
                        info = await column_info(table, column)
                        if info and info[0] == "NO":
                            try:
                                await conn.exec_driver_sql(
                                    f"ALTER TABLE {table} MODIFY COLUMN {column} TEXT NULL"
                                )
                            except Exception:
                                pass
                    elif table == "vehicle_inspection" and column == "report":
                        try:
                            await conn.exec_driver_sql(
                                "ALTER TABLE vehicle_inspection MODIFY COLUMN report TEXT NOT NULL"
                            )
                        except Exception:
                            pass
                    elif table == "security_epp_report" and column == "summary":
                        try:
                            await conn.exec_driver_sql(
                                "ALTER TABLE security_epp_report MODIFY COLUMN summary TEXT NOT NULL"
                            )
                        except Exception:
                            pass
                    elif table == "security_epp_report" and column == "recommendations":
                        try:
                            await conn.exec_driver_sql(
                                "ALTER TABLE security_epp_report MODIFY COLUMN recommendations TEXT NULL"
                            )
                        except Exception:
                            pass
                    elif table == "safety_permit" and column == "extracted_text":
                        try:
                            await conn.exec_driver_sql(
                                "ALTER TABLE safety_permit MODIFY COLUMN extracted_text TEXT NOT NULL"
                            )
                        except Exception:
                            pass

            if await column_exists("vehicle_inspection", "username"):
                info = await column_info("vehicle_inspection", "username")
                if info and info[0] == "NO":
                    try:
                        await conn.exec_driver_sql(
                            "ALTER TABLE vehicle_inspection MODIFY COLUMN username VARCHAR(255) NULL"
                        )
                    except Exception:
                        pass

            if await column_exists("user", "photo_data"):
                try:
                    query = text(
                        "SELECT DATA_TYPE FROM information_schema.columns "
                        "WHERE table_schema = DATABASE() AND table_name = :table AND column_name = :column"
                    )
                    result = await conn.execute(query, {"table": "user", "column": "photo_data"})
                    row = result.one_or_none()
                    if row:
                        data_type = (row[0] or "").lower()
                        if data_type != "longtext":
                            try:
                                await conn.exec_driver_sql(
                                    "ALTER TABLE user MODIFY COLUMN photo_data LONGTEXT NULL"
                                )
                            except Exception:
                                pass
                except Exception:
                    pass
    except Exception as exc:
        raise RuntimeError("Database initialization failed") from exc
