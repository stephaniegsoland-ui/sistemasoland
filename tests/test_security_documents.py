from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel
from starlette.datastructures import Headers
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.api.endpoints import environment, safety_permits
from app.models.user import User


class DepartmentDocumentUploadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = TemporaryDirectory()
        database_path = (Path(self.temp_dir.name) / "department-documents.db").as_posix()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{database_path}")
        async with self.engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.create_all)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.session_factory() as session:
            self.user = User(
                username="documents_test",
                email="documents-test@example.com",
                hashed_password="not-a-real-password",
            )
            session.add(self.user)
            await session.commit()
            await session.refresh(self.user)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.temp_dir.cleanup()

    async def test_security_document_is_persisted_and_deleted_with_its_file(self):
        files_dir = Path(self.temp_dir.name) / "security-files"
        files_dir.mkdir()
        uploaded_file = StarletteUploadFile(
            file=BytesIO(b"security document"),
            filename="procedure.pdf",
            headers=Headers({"content-type": "application/pdf"}),
        )

        with patch.object(safety_permits, "SECURITY_DOCUMENTS_DIR", files_dir):
            async with self.session_factory() as session:
                created = await safety_permits.upload_security_document(
                    title="  Procedimiento  ",
                    category="Procedimientos",
                    notes="Revisión anual",
                    file=uploaded_file,
                    session=session,
                    user=self.user,
                )
                document_id = created.id

            async with self.session_factory() as session:
                listed = await safety_permits.list_security_documents(session, self.user)
                self.assertEqual(len(listed), 1)
                self.assertEqual(listed[0].title, "Procedimiento")
                self.assertEqual(listed[0].notes, "Revisión anual")

                response = await safety_permits.download_security_document(document_id, session, self.user)
                self.assertEqual(Path(response.path).read_bytes(), b"security document")
                await safety_permits.delete_security_document(document_id, session, self.user)
                self.assertFalse(Path(response.path).exists())

        await uploaded_file.close()

    async def test_environment_accepts_cad_file_extensions(self):
        files_dir = Path(self.temp_dir.name) / "environment-files"
        files_dir.mkdir()
        uploaded_file = StarletteUploadFile(
            file=BytesIO(b"environment drawing"),
            filename="environment-plan.dwg",
            headers=Headers({"content-type": "application/octet-stream"}),
        )

        with patch.object(environment, "STATIC_ENVIRONMENT_DIR", files_dir):
            async with self.session_factory() as session:
                created = await environment.upload_document(
                    title="Plano ambiental",
                    doc_type="CAD",
                    owner="Dpto. Ambiente",
                    comment=None,
                    file=uploaded_file,
                    session=session,
                    user=self.user,
                )

            stored_path = files_dir / Path(created.file_name).name
            self.assertEqual(stored_path.read_bytes(), b"environment drawing")

        await uploaded_file.close()


if __name__ == "__main__":
    unittest.main()
