import hashlib
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
import tempfile

from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.departments.models import AcademicDepartment, ServiceDepartment
from apps.documents.models import Document
from apps.documents.services import (
    build_request_document_path,
    get_request_media_folder,
)
from apps.requests.models import Request
from apps.services.models import Service, ServiceDocument
from apps.students.models import Student
from apps.workflow.models import WorkflowStep


class RequestNumberDocumentStorageTests(TestCase):
    """Verify request_number-based media folders, compatibility, and migration."""

    @classmethod
    def setUpTestData(cls):
        cls.student_role = Role.objects.create(name="STUDENT")
        cls.staff_role = Role.objects.create(name="SERVICE_DEPT_STAFF")

        cls.service_dept = ServiceDepartment.objects.create(
            code="COE", name="Controller of Examinations"
        )
        cls.other_dept = ServiceDepartment.objects.create(
            code="LIB", name="Library"
        )
        cls.academic_dept = AcademicDepartment.objects.create(
            code="DOC-TEST",
            stream="AIDED",
            degree="B.Sc.",
            branch="Computer Science",
            type="UG",
            category="SCIENCE",
        )

        cls.student_user = User.objects.create(
            username="doc-student-1",
            email="doc-student-1@example.test",
            password_hash="not-a-real-password",
            role_id=cls.student_role,
        )
        cls.student = Student.objects.create(
            register_number="DOC-TEST-001",
            name="Doc Test Student",
            user_id=cls.student_user,
            academic_department_id=cls.academic_dept,
            year_of_admission="2024",
            mobile_number="9000000001",
        )

        cls.other_student_user = User.objects.create(
            username="doc-student-2",
            email="doc-student-2@example.test",
            password_hash="not-a-real-password",
            role_id=cls.student_role,
        )
        cls.other_student = Student.objects.create(
            register_number="DOC-TEST-002",
            name="Other Test Student",
            user_id=cls.other_student_user,
            academic_department_id=cls.academic_dept,
            year_of_admission="2024",
            mobile_number="9000000002",
        )

        cls.staff_user = User.objects.create(
            username="doc-staff",
            email="doc-staff@example.test",
            password_hash="not-a-real-password",
            role_id=cls.staff_role,
            service_department_id=cls.service_dept,
        )
        cls.other_dept_staff = User.objects.create(
            username="doc-other-staff",
            email="doc-other-staff@example.test",
            password_hash="not-a-real-password",
            role_id=cls.staff_role,
            service_department_id=cls.other_dept,
        )

        cls.service = Service.objects.create(
            code="DOC-001",
            name="Document Storage Service",
            service_department_id=cls.service_dept,
        )
        cls.verification_step = WorkflowStep.objects.create(
            service_id=cls.service,
            step_order=1,
            step_name="Document Verification",
            step_kind="VERIFICATION",
            responsible_role_id=cls.staff_role,
            allowed_actions=["FORWARD", "RETURN"],
        )
        cls.service_doc = ServiceDocument.objects.create(
            service_id=cls.service,
            document_name="Transcript Proof",
            is_mandatory=True,
        )

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self._media_override = override_settings(
            MEDIA_ROOT=self.temp_dir.name,
            STORAGES={
                "default": {
                    "BACKEND": "django.core.files.storage.FileSystemStorage",
                    "OPTIONS": {"location": self.temp_dir.name},
                },
                "staticfiles": {
                    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
                },
            },
        )
        self._media_override.enable()
        self.addCleanup(self._media_override.disable)

        self.assertEqual(Path(default_storage.location), Path(self.temp_dir.name))
        self.assertIsInstance(default_storage._wrapped, FileSystemStorage)

        self.client = APIClient()
        self.draft_request = Request.objects.create(
            request_number="COE202700001",
            student_id=self.student,
            service_id=self.service,
            current_status="DRAFT",
        )
        self.submitted_request = Request.objects.create(
            request_number="COE202700002",
            student_id=self.student,
            service_id=self.service,
            current_status="SUBMITTED",
            current_step_id=self.verification_step,
        )

    def _uploaded_file(self, name="proof.pdf", content=b"%PDF-1.4 sample"):
        return SimpleUploadedFile(name, content, content_type="application/pdf")

    def test_upload_stores_document_under_request_number_folder(self):
        self.client.force_authenticate(user=self.student_user)
        payload = b"%PDF-1.4 uploaded bytes"

        res = self.client.post(
            f"/api/requests/{self.draft_request.id}/documents/",
            {
                "service_document_id": self.service_doc.id,
                "file": self._uploaded_file("marksheet.pdf", payload),
            },
            format="multipart",
            HTTP_HOST="localhost",
        )

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        doc = Document.objects.get(pk=res.data["id"])
        expected_prefix = f"requests/{self.draft_request.request_number}/"
        self.assertTrue(doc.file_path.startswith(expected_prefix))
        self.assertEqual(
            doc.file_hash, hashlib.sha256(payload).hexdigest()
        )
        self.assertTrue(default_storage.exists(doc.file_path))
        self.assertFalse(
            (Path(self.temp_dir.name) / "requests" / str(self.draft_request.id)).exists()
        )

    def test_student_and_staff_can_view_and_download_new_request_number_document(self):
        self.client.force_authenticate(user=self.student_user)
        payload = b"%PDF-1.4 viewable bytes"
        upload_res = self.client.post(
            f"/api/requests/{self.draft_request.id}/documents/",
            {
                "service_document_id": self.service_doc.id,
                "file": self._uploaded_file("certificate.pdf", payload),
            },
            format="multipart",
            HTTP_HOST="localhost",
        )
        self.assertEqual(upload_res.status_code, status.HTTP_201_CREATED)
        doc_id = upload_res.data["id"]

        # Move request out of DRAFT so department staff can access it too.
        self.draft_request.current_status = "SUBMITTED"
        self.draft_request.current_step_id = self.verification_step
        self.draft_request.save(update_fields=["current_status", "current_step_id"])

        for user, base_url in (
            (self.student_user, f"/api/requests/my/{self.draft_request.id}"),
            (self.staff_user, f"/api/department-queue/{self.draft_request.id}"),
        ):
            self.client.force_authenticate(user=user)
            for action, disposition in (
                ("view", "inline"),
                ("download", "attachment"),
            ):
                res = self.client.get(
                    f"{base_url}/documents/{doc_id}/{action}/",
                    HTTP_HOST="localhost",
                )
                self.assertEqual(res.status_code, status.HTTP_200_OK)
                self.assertEqual(res["Content-Type"], "application/pdf")
                self.assertEqual(res["X-Content-Type-Options"], "nosniff")
                self.assertIn(disposition, res["Content-Disposition"])
                self.assertEqual(b"".join(res.streaming_content), payload)

        # Cross-student and cross-department permissions remain enforced.
        self.client.force_authenticate(user=self.other_student_user)
        other_student_res = self.client.get(
            f"/api/requests/my/{self.draft_request.id}/documents/{doc_id}/view/",
            HTTP_HOST="localhost",
        )
        self.assertEqual(other_student_res.status_code, status.HTTP_404_NOT_FOUND)

        self.client.force_authenticate(user=self.other_dept_staff)
        other_staff_res = self.client.get(
            f"/api/department-queue/{self.draft_request.id}/documents/{doc_id}/view/",
            HTTP_HOST="localhost",
        )
        self.assertEqual(other_staff_res.status_code, status.HTTP_403_FORBIDDEN)

    def test_replace_document_moves_to_request_number_folder_and_deletes_old_file(self):
        legacy_path = default_storage.save(
            f"requests/{self.draft_request.id}/legacy-old.pdf",
            ContentFile(b"%PDF-1.4 legacy old"),
        )
        doc = Document.objects.create(
            request_id=self.draft_request,
            service_document_id=self.service_doc,
            file_path=legacy_path,
            file_hash=hashlib.sha256(b"%PDF-1.4 legacy old").hexdigest(),
            verification_status="PENDING",
        )

        self.client.force_authenticate(user=self.student_user)
        new_payload = b"%PDF-1.4 replacement content"
        with self.captureOnCommitCallbacks(execute=True):
            res = self.client.put(
                f"/api/requests/{self.draft_request.id}/documents/{doc.id}/replace/",
                {
                    "service_document_id": self.service_doc.id,
                    "file": self._uploaded_file("updated.pdf", new_payload),
                },
                format="multipart",
                HTTP_HOST="localhost",
            )

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertFalse(Document.objects.filter(pk=doc.id).exists())
        new_doc = Document.objects.get(pk=res.data["id"])
        self.assertTrue(
            new_doc.file_path.startswith(f"requests/{self.draft_request.request_number}/")
        )
        self.assertEqual(new_doc.file_hash, hashlib.sha256(new_payload).hexdigest())
        self.assertTrue(default_storage.exists(new_doc.file_path))
        self.assertFalse(default_storage.exists(legacy_path))

    def test_delete_document_removes_new_and_legacy_files(self):
        self.client.force_authenticate(user=self.student_user)

        # 1) New request_number-based file
        upload_res = self.client.post(
            f"/api/requests/{self.draft_request.id}/documents/",
            {
                "service_document_id": self.service_doc.id,
                "file": self._uploaded_file("new.pdf", b"%PDF-1.4 new"),
            },
            format="multipart",
            HTTP_HOST="localhost",
        )
        new_doc_id = upload_res.data["id"]
        new_path = upload_res.data["file_path"]
        self.assertTrue(default_storage.exists(new_path))

        del_res = self.client.delete(
            f"/api/requests/{self.draft_request.id}/documents/{new_doc_id}/",
            HTTP_HOST="localhost",
        )
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Document.objects.filter(pk=new_doc_id).exists())
        self.assertFalse(default_storage.exists(new_path))

        # 2) Legacy ID-based file
        legacy_path = default_storage.save(
            f"requests/{self.draft_request.id}/legacy.pdf",
            ContentFile(b"%PDF-1.4 legacy"),
        )
        legacy_doc = Document.objects.create(
            request_id=self.draft_request,
            service_document_id=self.service_doc,
            file_path=legacy_path,
            file_hash=hashlib.sha256(b"%PDF-1.4 legacy").hexdigest(),
            verification_status="PENDING",
        )
        del_legacy = self.client.delete(
            f"/api/requests/{self.draft_request.id}/documents/{legacy_doc.id}/",
            HTTP_HOST="localhost",
        )
        self.assertEqual(del_legacy.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Document.objects.filter(pk=legacy_doc.id).exists())
        self.assertFalse(default_storage.exists(legacy_path))

    def test_legacy_id_folder_and_counterpart_fallback_remain_accessible(self):
        legacy_bytes = b"%PDF-1.4 legacy stored under id"
        legacy_path = default_storage.save(
            f"requests/{self.submitted_request.id}/oldfile.pdf",
            ContentFile(legacy_bytes),
        )
        legacy_doc = Document.objects.create(
            request_id=self.submitted_request,
            service_document_id=self.service_doc,
            file_path=legacy_path,
            file_hash=hashlib.sha256(legacy_bytes).hexdigest(),
            verification_status="PENDING",
        )

        for user, endpoint in (
            (
                self.student_user,
                f"/api/requests/my/{self.submitted_request.id}/documents/{legacy_doc.id}/download/",
            ),
            (
                self.staff_user,
                f"/api/department-queue/{self.submitted_request.id}/documents/{legacy_doc.id}/view/",
            ),
        ):
            self.client.force_authenticate(user=user)
            res = self.client.get(endpoint, HTTP_HOST="localhost")
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            self.assertEqual(b"".join(res.streaming_content), legacy_bytes)

        # Simulate out-of-sync state: file moved to request_number folder while DB still has old path.
        migrated_path = default_storage.save(
            f"requests/{self.submitted_request.request_number}/oldfile.pdf",
            ContentFile(legacy_bytes),
        )
        default_storage.delete(legacy_path)

        self.client.force_authenticate(user=self.student_user)
        fallback_res = self.client.get(
            f"/api/requests/my/{self.submitted_request.id}/documents/{legacy_doc.id}/view/",
            HTTP_HOST="localhost",
        )
        self.assertEqual(fallback_res.status_code, status.HTTP_200_OK)
        self.assertEqual(b"".join(fallback_res.streaming_content), legacy_bytes)
        self.assertTrue(default_storage.exists(migrated_path))

    def test_request_number_folder_sanitization_prevents_path_traversal(self):
        self.assertEqual(
            get_request_media_folder(SimpleNamespace(request_number="COE202600145")),
            "COE202600145",
        )
        self.assertEqual(
            get_request_media_folder(SimpleNamespace(request_number="REQ-2026-0001")),
            "REQ-2026-0001",
        )

        unsafe = SimpleNamespace(request_number="../CS/IT:2027*01")
        path = build_request_document_path(unsafe, "MyFile.PDF")
        self.assertTrue(path.startswith("requests/CS_IT_2027_01/"))
        self.assertTrue(path.endswith(".pdf"))
        self.assertNotIn("..", path)

        with self.assertRaises(ValueError):
            get_request_media_folder(SimpleNamespace(request_number=".."))

    def test_migrate_document_folders_command_dry_run_execute_and_idempotency(self):
        legacy_payload = b"%PDF-1.4 migrate me"
        legacy_hash = hashlib.sha256(legacy_payload).hexdigest()
        legacy_path = default_storage.save(
            f"requests/{self.submitted_request.id}/migrated.pdf",
            ContentFile(legacy_payload),
        )
        doc_to_migrate = Document.objects.create(
            request_id=self.submitted_request,
            service_document_id=self.service_doc,
            file_path=legacy_path,
            file_hash=legacy_hash,
            verification_status="PENDING",
        )

        # Already-migrated document and synthetic seeder-style record should remain untouched.
        already_payload = b"%PDF-1.4 already migrated"
        already_path = default_storage.save(
            f"requests/{self.draft_request.request_number}/already.pdf",
            ContentFile(already_payload),
        )
        already_doc = Document.objects.create(
            request_id=self.draft_request,
            service_document_id=self.service_doc,
            file_path=already_path,
            file_hash=hashlib.sha256(already_payload).hexdigest(),
            verification_status="PENDING",
        )
        seeder_doc = Document.objects.create(
            request_id=self.draft_request,
            service_document_id=self.service_doc,
            file_path="documents/2026/08/marksheet.pdf",
            file_hash="0" * 64,
            verification_status="PENDING",
        )

        # 1) Dry run makes no changes
        dry_out = StringIO()
        call_command("migrate_document_folders", dry_run=True, stdout=dry_out)
        self.assertIn("DRY-RUN Summary: migrated=1, already_migrated=1, missing=0, skipped=1, errors=0", dry_out.getvalue())
        doc_to_migrate.refresh_from_db()
        self.assertEqual(doc_to_migrate.file_path, legacy_path)
        self.assertTrue(default_storage.exists(legacy_path))

        # 2) Real run moves file, updates DB, and deletes legacy file on commit
        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("migrate_document_folders", stdout=out)

        expected_new_path = f"requests/{self.submitted_request.request_number}/migrated.pdf"
        self.assertIn("Summary: migrated=1, already_migrated=1, missing=0, skipped=1, errors=0", out.getvalue())
        doc_to_migrate.refresh_from_db()
        already_doc.refresh_from_db()
        seeder_doc.refresh_from_db()

        self.assertEqual(doc_to_migrate.file_path, expected_new_path)
        self.assertEqual(already_doc.file_path, already_path)
        self.assertEqual(seeder_doc.file_path, "documents/2026/08/marksheet.pdf")
        self.assertTrue(default_storage.exists(expected_new_path))
        self.assertFalse(default_storage.exists(legacy_path))

        # 3) Re-run with --cleanup-empty-dirs is idempotent and removes empty legacy dir
        rerun_out = StringIO()
        call_command(
            "migrate_document_folders",
            cleanup_empty_dirs=True,
            stdout=rerun_out,
        )
        self.assertIn("Summary: migrated=0, already_migrated=2, missing=0, skipped=1, errors=0", rerun_out.getvalue())
        self.assertFalse(
            (Path(self.temp_dir.name) / "requests" / str(self.submitted_request.id)).exists()
        )

    def test_migrate_document_folders_handles_missing_and_checksum_mismatch(self):
        missing_path = f"requests/{self.submitted_request.id}/missing.pdf"
        missing_doc = Document.objects.create(
            request_id=self.submitted_request,
            service_document_id=self.service_doc,
            file_path=missing_path,
            file_hash="a" * 64,
            verification_status="PENDING",
        )

        corrupt_path = default_storage.save(
            f"requests/{self.draft_request.id}/corrupt.pdf",
            ContentFile(b"%PDF-1.4 actual bytes"),
        )
        corrupt_doc = Document.objects.create(
            request_id=self.draft_request,
            service_document_id=self.service_doc,
            file_path=corrupt_path,
            file_hash="b" * 64,
            verification_status="PENDING",
        )

        out = StringIO()
        err = StringIO()
        call_command("migrate_document_folders", stdout=out, stderr=err)

        self.assertIn("Summary: migrated=0, already_migrated=0, missing=1, skipped=0, errors=1", out.getvalue())
        self.assertIn("Checksum mismatch", err.getvalue())
        missing_doc.refresh_from_db()
        corrupt_doc.refresh_from_db()
        self.assertEqual(missing_doc.file_path, missing_path)
        self.assertEqual(corrupt_doc.file_path, corrupt_path)
        self.assertTrue(default_storage.exists(corrupt_path))
