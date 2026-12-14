from uuid import uuid4

from django.core import mail
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.documents.models import Document
from apps.requests.models import Request
from apps.services.models import Service, ServiceDocument
from apps.workflow.models import WorkflowHistory, WorkflowStep


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class DepartmentQueueTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        from seeders.runner import SEEDERS, run_seeder
        for s in SEEDERS:
            run_seeder(s)
        # The runner's SEEDERS list omits request_seeder and no seeder creates
        # the LIB department users this suite expects; add both fixtures here
        # so the suite runs against a fresh test database.
        run_seeder("request_seeder")
        from django.contrib.auth.hashers import make_password

        from apps.accounts.models import Role
        from apps.departments.models import ServiceDepartment

        lib_dept, _ = ServiceDepartment.objects.get_or_create(
            code="LIB", defaults={"name": "Library"}
        )
        User.objects.get_or_create(
            username="LIB_ADMIN",
            defaults={
                "email": "lib.admin@example.com",
                "password_hash": make_password("jmc"),
                "role_id": Role.objects.get(name="SERVICE_DEPT_ADMIN"),
                "service_department_id": lib_dept,
                "is_active": True,
            },
        )
        User.objects.get_or_create(
            username="LIB_STAFF",
            defaults={
                "email": "lib.staff@example.com",
                "password_hash": make_password("jmc"),
                "role_id": Role.objects.get(name="SERVICE_DEPT_STAFF"),
                "service_department_id": lib_dept,
                "is_active": True,
            },
        )

    def setUp(self):
        self.client = APIClient()
        self.sysadmin = User.objects.get(username="SYSTEM_ADMIN")
        self.coe_admin = User.objects.get(username="COE_ADMIN")
        self.coe_staff = User.objects.get(username="COE_STAFF")
        self.lib_admin = User.objects.get(username="LIB_ADMIN")
        self.lib_staff = User.objects.get(username="LIB_STAFF")
        self.student_user = User.objects.get(username="24MCA066")

    # ----------------------------------------------------------------------
    # 1. Department staff can retrieve authorized queue requests
    # ----------------------------------------------------------------------
    def test_01_staff_can_retrieve_authorized_queue_requests(self):
        self.client.force_authenticate(user=self.coe_staff)
        res = self.client.get("/api/department-queue/", HTTP_HOST="localhost")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        # All requests returned must belong to COE and have current step for SERVICE_DEPT_STAFF
        self.assertTrue(len(results) > 0)
        for item in results:
            self.assertEqual(item["responsible_role"], "SERVICE_DEPT_STAFF")
            self.assertIn("request_number", item)
            self.assertIn("service_name", item)
            self.assertIn("current_status", item)

    # ----------------------------------------------------------------------
    # 2. Users cannot retrieve requests outside their department
    # ----------------------------------------------------------------------
    def test_02_users_cannot_retrieve_requests_outside_their_department(self):
        # COE request REQ-2026-0001
        coe_req = Request.objects.get(request_number="REQ-2026-0001")
        # LIB staff and LIB admin attempt to access COE request
        self.client.force_authenticate(user=self.lib_staff)
        res_staff = self.client.get(f"/api/department-queue/{coe_req.id}/", HTTP_HOST="localhost")
        self.assertEqual(res_staff.status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.lib_admin)
        res_admin = self.client.get(f"/api/department-queue/{coe_req.id}/", HTTP_HOST="localhost")
        self.assertEqual(res_admin.status_code, status.HTTP_403_FORBIDDEN)

    # ----------------------------------------------------------------------
    # 3. SYSTEM_ADMIN can access requests across departments
    # ----------------------------------------------------------------------
    def test_03_system_admin_can_access_requests_across_departments(self):
        self.client.force_authenticate(user=self.sysadmin)
        res = self.client.get("/api/department-queue/", HTTP_HOST="localhost")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertTrue(len(results) >= 5)

        # Can access detail of COE request
        coe_req = Request.objects.get(request_number="REQ-2026-0001")
        detail_res = self.client.get(f"/api/department-queue/{coe_req.id}/", HTTP_HOST="localhost")
        self.assertEqual(detail_res.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_res.data["request_number"], "REQ-2026-0001")
        student = coe_req.student_id
        self.assertEqual(detail_res.data["student"]["degree"], student.academic_department_id.degree)
        self.assertEqual(
            detail_res.data["student"]["department_name"],
            student.academic_department_id.branch,
        )
        self.assertEqual(detail_res.data["student"]["dob"], student.dob.isoformat())
        self.assertEqual(detail_res.data["student"]["email"], student.user_id.email)

    # ----------------------------------------------------------------------
    # 4. Users cannot act on workflow steps they are not authorized to handle
    # ----------------------------------------------------------------------
    def test_04_users_cannot_act_on_unauthorized_workflow_steps(self):
        # Model an admin-owned issuance step so staff are forbidden from acting on it.
        req_issuance_step = Request.objects.get(request_number="REQ-2026-0002")
        issuance_step = req_issuance_step.current_step_id
        issuance_step.responsible_role_id = self.coe_admin.role_id
        issuance_step.save(update_fields=["responsible_role_id", "updated_at"])
        self.client.force_authenticate(user=self.coe_staff)
        res = self.client.post(
            f"/api/department-queue/{req_issuance_step.id}/issue/",
            data={"remarks": "Staff trying to issue an admin-owned step"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

        # COE Admin attempting forward on staff step (REQ-2026-0001, Step 1 is staff)
        req_staff_step = Request.objects.get(request_number="REQ-2026-0001")
        self.client.force_authenticate(user=self.coe_admin)
        res_admin = self.client.post(
            f"/api/department-queue/{req_staff_step.id}/forward/",
            data={"remarks": "Admin trying to forward staff step"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_admin.status_code, status.HTTP_403_FORBIDDEN)

    # ----------------------------------------------------------------------
    # 5. Approval is removed and completion must be allowed by the step
    # ----------------------------------------------------------------------
    def test_05_approval_is_removed_and_disallowed_completion_is_rejected(self):
        req = Request.objects.get(request_number="REQ-2026-0001")
        self.client.force_authenticate(user=self.coe_staff)

        res_approve = self.client.post(
            f"/api/department-queue/{req.id}/approve/",
            data={"remarks": "Approval is no longer available"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_approve.status_code, status.HTTP_404_NOT_FOUND)

        res_comp = self.client.post(
            f"/api/department-queue/{req.id}/complete/",
            data={"remarks": "Complete is not allowed at step 1"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_comp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_staff_can_complete_request_when_current_step_allows_it(self):
        req = Request.objects.get(request_number="REQ-2026-0001")
        completion_step = WorkflowStep.objects.get(
            service_id=req.service_id,
            step_order=4,
        )
        issuance_step = WorkflowStep.objects.get(
            service_id=req.service_id,
            step_order=5,
        )
        req.current_step_id = completion_step
        req.current_status = "PROCESSING"
        req.save(update_fields=["current_step_id", "current_status", "updated_at"])
        self.client.force_authenticate(user=self.coe_staff)

        complete_response = self.client.post(
            f"/api/department-queue/{req.id}/complete/",
            data={"remarks": "Processing completed"},
            format="json",
            HTTP_HOST="localhost",
        )

        self.assertEqual(complete_response.status_code, status.HTTP_200_OK)
        req.refresh_from_db()
        self.assertEqual(req.current_status, "COMPLETED")
        self.assertEqual(req.current_step_id, issuance_step)
        self.assertIsNone(req.completed_at)

        issue_response = self.client.post(
            f"/api/department-queue/{req.id}/issue/",
            data={"remarks": "Issued to student"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(issue_response.status_code, status.HTTP_200_OK)
        req.refresh_from_db()
        self.assertEqual(req.current_status, "ISSUED")
        self.assertIsNotNone(req.completed_at)

    # ----------------------------------------------------------------------
    # 6. Department admins cannot act on the staff issuance stage
    # ----------------------------------------------------------------------
    def test_06_dept_admin_cannot_issue_at_staff_only_stage(self):
        # REQ-2026-0002 is at the staff-only issuance step
        req = Request.objects.get(request_number="REQ-2026-0002")
        self.client.force_authenticate(user=self.coe_admin)

        res_issue = self.client.post(
            f"/api/department-queue/{req.id}/issue/",
            data={"remarks": "Certificate collected and issued."},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_issue.status_code, status.HTTP_403_FORBIDDEN)

    # ----------------------------------------------------------------------
    # 7. Required documents must be verified before forwarding
    # ----------------------------------------------------------------------
    def test_07_required_documents_must_be_verified_before_forwarding(self):
        # REQ-2026-0001 has 1 VERIFIED and 1 PENDING document
        req = Request.objects.get(request_number="REQ-2026-0001")
        self.client.force_authenticate(user=self.coe_staff)
        self.assertEqual(req.current_status, "SUBMITTED")

        # Forward should fail because passport photo is PENDING
        res = self.client.post(
            f"/api/department-queue/{req.id}/forward/",
            data={"remarks": "Forwarding with pending docs"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("unverified_documents", res.data)

        # Now verify all pending documents
        pending_docs = Document.objects.filter(request_id=req, verification_status="PENDING")
        for doc in pending_docs:
            v_res = self.client.patch(
                f"/api/department-queue/{req.id}/documents/{doc.id}/",
                data={"verification_status": "VERIFIED"},
                format="json",
                HTTP_HOST="localhost",
            )
            self.assertEqual(v_res.status_code, status.HTTP_200_OK)

        req.refresh_from_db()
        self.assertEqual(req.current_status, "VERIFIED")

        # Now forward should succeed
        res_ok = self.client.post(
            f"/api/department-queue/{req.id}/forward/",
            data={"remarks": "All documents verified. Forwarding to preparation step."},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)
        req.refresh_from_db()
        self.assertEqual(req.current_step_id.step_order, 3)
        self.assertEqual(req.current_status, "PROCESSING")

    # ----------------------------------------------------------------------
    # 8. Invalid workflow transitions are rejected
    # ----------------------------------------------------------------------
    def test_08_invalid_workflow_transitions_rejected(self):
        # REQ-2026-0005 is ISSUED — no actions are allowed after issuance
        req = Request.objects.get(request_number="REQ-2026-0005")
        self.client.force_authenticate(user=self.coe_staff)

        res = self.client.post(
            f"/api/department-queue/{req.id}/issue/",
            data={"remarks": "Trying to issue an already issued request"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        # Cannot complete a request that has not reached the completion step
        req_sub = Request.objects.get(request_number="REQ-2026-0003")
        res_comp = self.client.post(
            f"/api/department-queue/{req_sub.id}/complete/",
            data={"remarks": "Trying to complete submitted request"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_comp.status_code, status.HTTP_400_BAD_REQUEST)

    # ----------------------------------------------------------------------
    # 9. Return fails without remarks
    # ----------------------------------------------------------------------
    def test_09_return_fails_without_remarks(self):
        req = Request.objects.get(request_number="REQ-2026-0001")
        self.client.force_authenticate(user=self.coe_staff)

        # Empty string
        res_empty = self.client.post(
            f"/api/department-queue/{req.id}/return/",
            data={"remarks": ""},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_empty.status_code, status.HTTP_400_BAD_REQUEST)

        # Whitespace-only
        res_whitespace = self.client.post(
            f"/api/department-queue/{req.id}/return/",
            data={"remarks": "   \n\t  "},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_whitespace.status_code, status.HTTP_400_BAD_REQUEST)

    # ----------------------------------------------------------------------
    # 10. Reject fails without remarks
    # ----------------------------------------------------------------------
    def test_10_reject_fails_without_remarks(self):
        # There is no standalone /reject/ endpoint: rejecting a mandatory
        # document returns the request, which requires remarks. Rejecting a
        # PENDING mandatory document without remarks must fail with 400.
        req = Request.objects.get(request_number="REQ-2026-0001")
        self.client.force_authenticate(user=self.sysadmin)
        document = Document.objects.filter(
            request_id=req,
            service_document_id__is_mandatory=True,
            verification_status="PENDING",
        ).first()
        self.assertIsNotNone(document)

        # Empty string
        res_empty = self.client.patch(
            f"/api/department-queue/{req.id}/documents/{document.id}/",
            data={"verification_status": "REJECTED", "rejection_remarks": ""},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_empty.status_code, status.HTTP_400_BAD_REQUEST)

        # Whitespace-only
        res_whitespace = self.client.patch(
            f"/api/department-queue/{req.id}/documents/{document.id}/",
            data={"verification_status": "REJECTED", "rejection_remarks": "   "},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_whitespace.status_code, status.HTTP_400_BAD_REQUEST)

    # ----------------------------------------------------------------------
    # 11. Valid transitions update the request's current step and status
    # ----------------------------------------------------------------------
    def test_11_valid_transitions_update_step_and_status(self):
        req = Request.objects.get(request_number="REQ-2026-0001")
        self.client.force_authenticate(user=self.coe_staff)

        res_return = self.client.post(
            f"/api/department-queue/{req.id}/return/",
            data={"remarks": "Please provide clearer certificate scans."},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_return.status_code, status.HTTP_200_OK)
        req.refresh_from_db()
        self.assertEqual(req.current_status, "RETURNED")

    # ----------------------------------------------------------------------
    # 12. Every successful transition creates exactly one workflow history entry
    # ----------------------------------------------------------------------
    def test_12_transition_creates_exactly_one_history_entry(self):
        req = Request.objects.get(request_number="REQ-2026-0001")
        initial_history_count = WorkflowHistory.objects.filter(request_id=req).count()
        self.client.force_authenticate(user=self.coe_staff)

        res = self.client.post(
            f"/api/department-queue/{req.id}/return/",
            data={"remarks": "Return note for audit"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        new_history_count = WorkflowHistory.objects.filter(request_id=req).count()
        self.assertEqual(new_history_count, initial_history_count + 1)

        latest_entry = WorkflowHistory.objects.filter(request_id=req).order_by("-action_at").first()
        self.assertEqual(latest_entry.action, "RETURN")
        self.assertEqual(latest_entry.remarks, "Return note for audit")
        self.assertEqual(latest_entry.action_by_user_id, self.coe_staff)

    # ----------------------------------------------------------------------
    # 13. Every successful transition generates the appropriate student notification
    # ----------------------------------------------------------------------
    def test_13_transition_generates_student_notification(self):
        req = Request.objects.get(request_number="REQ-2026-0001")
        mail.outbox = []
        self.client.force_authenticate(user=self.coe_staff)

        with self.captureOnCommitCallbacks(execute=True):
            res = self.client.post(
                f"/api/department-queue/{req.id}/return/",
                data={"remarks": "Resubmit with correction"},
                format="json",
                HTTP_HOST="localhost",
            )
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        # RETURNED email (seeded template + DEFAULT_STATUS_MESSAGES fallback)
        # goes to the applicant student only.
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, [req.student_id.user_id.email])
        self.assertIn("REQ-2026-0001", sent.subject)
        self.assertIn("Resubmit with correction", sent.body)

    # ----------------------------------------------------------------------
    # 14. Document verification updates the correct document
    # ----------------------------------------------------------------------
    def test_14_document_verification_updates_correct_document(self):
        req = Request.objects.get(request_number="REQ-2026-0001")
        doc = Document.objects.filter(request_id=req, verification_status="PENDING").first()
        self.assertIsNotNone(doc)
        self.client.force_authenticate(user=self.coe_staff)

        # Reject document with remarks
        res = self.client.patch(
            f"/api/department-queue/{req.id}/documents/{doc.id}/",
            data={
                "verification_status": "REJECTED",
                "rejection_remarks": "Photo is blurry and not within specifications.",
            },
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        doc.refresh_from_db()
        self.assertEqual(doc.verification_status, "REJECTED")
        self.assertEqual(doc.rejection_remarks, "Photo is blurry and not within specifications.")

    # ----------------------------------------------------------------------
    # 15. A document belonging to another request cannot be modified
    # ----------------------------------------------------------------------
    def test_15_document_belonging_to_another_request_cannot_be_modified(self):
        req_1 = Request.objects.get(request_number="REQ-2026-0001")
        req_4 = Request.objects.get(request_number="REQ-2026-0004")
        doc_4 = Document.objects.filter(request_id=req_4).first()
        self.assertIsNotNone(doc_4)

        self.client.force_authenticate(user=self.coe_staff)
        # Attempt to modify doc_4 through req_1 URL
        res = self.client.patch(
            f"/api/department-queue/{req_1.id}/documents/{doc_4.id}/",
            data={"verification_status": "VERIFIED"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    # ----------------------------------------------------------------------
    # 16. History is returned in chronological order
    # ----------------------------------------------------------------------
    def test_16_history_returned_in_chronological_order(self):
        req = Request.objects.get(request_number="REQ-2026-0001")
        self.client.force_authenticate(user=self.coe_staff)

        res = self.client.get(f"/api/department-queue/{req.id}/history/", HTTP_HOST="localhost")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        history = res.data.get("history", [])
        self.assertTrue(len(history) >= 2)

        timestamps = [h["action_at"] for h in history]
        self.assertEqual(timestamps, sorted(timestamps))

    # ----------------------------------------------------------------------
    # 17. Queue roles can view and download request documents
    # ----------------------------------------------------------------------
    def test_17_queue_roles_can_view_and_download_documents(self):
        req = Request.objects.get(request_number="REQ-2026-0001")
        doc = Document.objects.filter(request_id=req).first()
        self.assertIsNotNone(doc)

        file_path = default_storage.save(
            "test-documents/department-queue-document.pdf",
            ContentFile(b"%PDF-1.4 test document"),
        )
        original_path = doc.file_path
        doc.file_path = file_path
        doc.save(update_fields=["file_path"])

        try:
            for user in (self.sysadmin, self.coe_admin, self.coe_staff):
                self.client.force_authenticate(user=user)
                for action, disposition in (
                    ("view", "inline"),
                    ("download", "attachment"),
                ):
                    response = self.client.get(
                        f"/api/department-queue/{req.id}/documents/{doc.id}/{action}/",
                        HTTP_HOST="localhost",
                    )
                    self.assertEqual(response.status_code, status.HTTP_200_OK)
                    self.assertEqual(response["Content-Type"], "application/pdf")
                    self.assertIn(disposition, response["Content-Disposition"])
                    self.assertEqual(
                        b"".join(response.streaming_content),
                        b"%PDF-1.4 test document",
                    )
        finally:
            doc.file_path = original_path
            doc.save(update_fields=["file_path"])
            default_storage.delete(file_path)

    # ----------------------------------------------------------------------
    # 18. Missing request documents return a clear not-found response
    # ----------------------------------------------------------------------
    def test_18_missing_document_file_returns_not_found(self):
        req = Request.objects.get(request_number="REQ-2026-0001")
        doc = Document.objects.filter(request_id=req).first()
        self.assertIsNotNone(doc)
        doc.file_path = f"test-documents/missing-{uuid4().hex}.pdf"
        doc.save(update_fields=["file_path"])
        self.client.force_authenticate(user=self.sysadmin)

        for action in ("view", "download"):
            response = self.client.get(
                f"/api/department-queue/{req.id}/documents/{doc.id}/{action}/",
                HTTP_HOST="localhost",
            )
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
            self.assertEqual(response.data["detail"], "Document file is unavailable.")
