from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.departments.models import AcademicDepartment, ServiceDepartment
from apps.documents.models import Document
from apps.payments.models import Payment, PaymentStatuses
from apps.requests.models import Request
from apps.services.models import Service, ServiceDocument
from apps.services.serializers import ServiceDocumentSerializer
from apps.services.document_validation import (
    are_documents_verified,
    validate_request_document_requirements,
)
from apps.students.models import Student
from apps.workflow.models import WorkflowStep


class GroupServiceDocumentTests(TestCase):
    def setUp(self):
        # Roles
        self.staff_role = Role.objects.create(name="SERVICE_DEPT_STAFF")
        self.admin_role = Role.objects.create(name="SERVICE_DEPT_ADMIN")
        self.student_role = Role.objects.create(name="STUDENT")

        # Department
        self.department = ServiceDepartment.objects.create(
            code="GRP-DEPT",
            name="Group Test Department",
        )

        # Users
        self.dept_admin = User.objects.create(
            username="grp-dept-admin",
            email="grp-admin@example.test",
            password_hash="pwd",
            role_id=self.admin_role,
            service_department_id=self.department,
        )
        self.dept_staff = User.objects.create(
            username="grp-dept-staff",
            email="grp-staff@example.test",
            password_hash="pwd",
            role_id=self.staff_role,
            service_department_id=self.department,
        )

        self.academic_dept = AcademicDepartment.objects.create(
            code="GRP-ACAD",
            stream="Aided",
            degree="B.Sc.",
            branch="Computer Science",
            type="UG",
            category="SCIENCE",
        )
        self.student_user = User.objects.create(
            username="grp-student",
            email="grp-student@example.test",
            password_hash="pwd",
            role_id=self.student_role,
        )
        self.student = Student.objects.create(
            register_number="GRP-STU-001",
            name="Group Test Student",
            user_id=self.student_user,
            academic_department_id=self.academic_dept,
            year_of_admission="2024",
            mobile_number="9876543210",
        )

        # Service
        self.service = Service.objects.create(
            code="GRP-SRV-001",
            name="Group Proof Service",
            service_department_id=self.department,
            base_fee=100.00,
            status=True,
        )

        # Workflow steps
        self.payment_step = WorkflowStep.objects.create(
            service_id=self.service,
            step_order=1,
            step_name="Payment Verification",
            step_kind="PAYMENT_VERIFY",
            responsible_role_id=self.staff_role,
            allowed_actions=["FORWARD", "REJECT"],
        )
        self.verification_step = WorkflowStep.objects.create(
            service_id=self.service,
            step_order=2,
            step_name="Document Verification",
            step_kind="VERIFICATION",
            responsible_role_id=self.staff_role,
            allowed_actions=["FORWARD", "REJECT"],
        )
        self.completion_step = WorkflowStep.objects.create(
            service_id=self.service,
            step_order=3,
            step_name="Service Completion",
            step_kind="COMPLETION",
            responsible_role_id=self.staff_role,
            allowed_actions=["FORWARD", "COMPLETE"],
        )

        self.client = APIClient()

    def _create_draft_request(self):
        request_obj = Request.objects.create(
            request_number=f"REQ-GRP-{timezone.now().timestamp()}",
            student_id=self.student,
            service_id=self.service,
            current_status="DRAFT",
        )
        Payment.objects.create(
            request_id=request_obj,
            amount=self.service.base_fee,
            payment_status=PaymentStatuses.PENDING,
        )
        return request_obj

    # ------------------------------------------------------------------
    # 1. Model Normalization & Constraints
    # ------------------------------------------------------------------
    def test_group_key_trim_and_lowercase_normalization(self):
        doc = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Aadhaar Card",
            group_key="  Identity_Proof  ",
        )
        doc.refresh_from_db()
        self.assertEqual(doc.group_key, "identity_proof")
        # When group_key is set, is_mandatory is coerced to False
        self.assertFalse(doc.is_mandatory)

    def test_empty_or_whitespace_group_key_becomes_none(self):
        doc = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Bonafide Certificate",
            group_key="   ",
            is_mandatory=True,
        )
        doc.refresh_from_db()
        self.assertIsNone(doc.group_key)
        self.assertTrue(doc.is_mandatory)

    def test_individually_mandatory_preserves_mandatory_true(self):
        doc = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Transfer Certificate",
            group_key=None,
            is_mandatory=True,
        )
        doc.refresh_from_db()
        self.assertIsNone(doc.group_key)
        self.assertTrue(doc.is_mandatory)

    def test_serializer_validation_rejects_invalid_characters(self):
        serializer = ServiceDocumentSerializer(data={
            "document_name": "Invalid Group Doc",
            "group_key": "identity proof with spaces!",
            "is_mandatory": True,
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn("group_key", serializer.errors)

    def test_serializer_normalizes_and_coerces_mandatory(self):
        serializer = ServiceDocumentSerializer(data={
            "document_name": "Valid Group Doc",
            "group_key": "  Identity_Proof  ",
            "is_mandatory": True,
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["group_key"], "identity_proof")
        self.assertFalse(serializer.validated_data["is_mandatory"])

    # ------------------------------------------------------------------
    # 2. Single Group Validation (Any One Required)
    # ------------------------------------------------------------------
    def test_single_group_submission_validation(self):
        # Configure group: identity_proof (Aadhaar or PAN)
        aadhaar = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Aadhaar Card",
            group_key="identity_proof",
        )
        pan = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="PAN Card",
            group_key="identity_proof",
        )

        draft = self._create_draft_request()
        self.client.force_authenticate(user=self.student_user)

        # Attempt submit without uploading any document -> Fails 400
        res = self.client.post(
            f"/api/requests/{draft.id}/submit/",
            {"offline_payment_acknowledged": True},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("missing_documents", res.data)
        self.assertIn("missing_groups", res.data)
        self.assertIn("detail", res.data)
        self.assertIn("identity_proof", res.data["detail"])

        # Upload Aadhaar Card -> Submitting now succeeds
        Document.objects.create(
            request_id=draft,
            service_document_id=aadhaar,
            file_path="requests/test/aadhaar.pdf",
            file_hash="hash1",
            verification_status="PENDING",
        )
        res_success = self.client.post(
            f"/api/requests/{draft.id}/submit/",
            {"offline_payment_acknowledged": True},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res_success.status_code, status.HTTP_200_OK)

    # ------------------------------------------------------------------
    # 3. Multiple Groups Under the Same Service
    # ------------------------------------------------------------------
    def test_multiple_groups_under_same_service(self):
        # Group 1: identity_proof
        aadhaar = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Aadhaar Card",
            group_key="identity_proof",
        )
        pan = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="PAN Card",
            group_key="identity_proof",
        )

        # Group 2: address_proof
        eb_bill = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Electricity Bill",
            group_key="address_proof",
        )
        ration_card = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Ration Card",
            group_key="address_proof",
        )

        draft = self._create_draft_request()

        # Upload only Aadhaar (Group 1 satisfied, Group 2 unsatisfied)
        Document.objects.create(
            request_id=draft,
            service_document_id=aadhaar,
            file_path="requests/test/aadhaar.pdf",
            file_hash="hash1",
            verification_status="PENDING",
        )

        val_result = validate_request_document_requirements(draft)
        self.assertFalse(val_result["is_submission_valid"])
        self.assertEqual(len(val_result["missing_groups"]), 1)
        self.assertEqual(val_result["missing_groups"][0]["group_key"], "address_proof")

        # Now upload Ration Card (Group 2 satisfied)
        Document.objects.create(
            request_id=draft,
            service_document_id=ration_card,
            file_path="requests/test/ration.pdf",
            file_hash="hash2",
            verification_status="PENDING",
        )

        val_result_ok = validate_request_document_requirements(draft)
        self.assertTrue(val_result_ok["is_submission_valid"])
        self.assertEqual(len(val_result_ok["missing_documents"]), 0)

    # ------------------------------------------------------------------
    # 4. Mixed Requirements: Individually Mandatory + Group + Optional
    # ------------------------------------------------------------------
    def test_mixed_mandatory_grouped_and_optional(self):
        # 1. Individually Mandatory
        tc = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Transfer Certificate",
            group_key=None,
            is_mandatory=True,
        )
        # 2. Group-based (identity_proof)
        aadhaar = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Aadhaar Card",
            group_key="identity_proof",
        )
        pan = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="PAN Card",
            group_key="identity_proof",
        )
        # 3. Optional
        sports_cert = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Sports Certificate",
            group_key=None,
            is_mandatory=False,
        )

        draft = self._create_draft_request()

        # Step A: Only upload Aadhaar -> Missing Transfer Certificate
        doc_aadhaar = Document.objects.create(
            request_id=draft,
            service_document_id=aadhaar,
            file_path="requests/test/aadhaar.pdf",
            file_hash="h1",
            verification_status="PENDING",
        )
        res_a = validate_request_document_requirements(draft)
        self.assertFalse(res_a["is_submission_valid"])
        self.assertIn("Transfer Certificate", res_a["missing_documents"])

        # Step B: Remove Aadhaar, upload only TC -> Missing identity_proof group
        doc_aadhaar.delete()
        Document.objects.create(
            request_id=draft,
            service_document_id=tc,
            file_path="requests/test/tc.pdf",
            file_hash="h2",
            verification_status="PENDING",
        )
        res_b = validate_request_document_requirements(draft)
        self.assertFalse(res_b["is_submission_valid"])
        self.assertEqual(res_b["missing_groups"][0]["group_key"], "identity_proof")

        # Step C: Upload TC and PAN -> Valid (even though optional sports cert is omitted)
        Document.objects.create(
            request_id=draft,
            service_document_id=pan,
            file_path="requests/test/pan.pdf",
            file_hash="h3",
            verification_status="PENDING",
        )
        res_c = validate_request_document_requirements(draft)
        self.assertTrue(res_c["is_submission_valid"])

    # ------------------------------------------------------------------
    # 5. Department Queue Verification with Group Documents
    # ------------------------------------------------------------------
    def test_department_queue_verification_and_forwarding(self):
        aadhaar = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Aadhaar Card",
            group_key="identity_proof",
        )
        pan = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="PAN Card",
            group_key="identity_proof",
        )

        # Submitted request with Aadhaar uploaded
        request_obj = Request.objects.create(
            request_number="REQ-QUEUE-TEST",
            student_id=self.student,
            service_id=self.service,
            current_status="SUBMITTED",
            current_step_id=self.verification_step,
            submitted_at=timezone.now(),
        )
        uploaded_doc = Document.objects.create(
            request_id=request_obj,
            service_document_id=aadhaar,
            file_path="requests/queue/aadhaar.pdf",
            file_hash="hash_aadhaar",
            verification_status="PENDING",
        )

        # When verification_status is PENDING, forwarding is blocked
        self.assertFalse(are_documents_verified(request_obj))
        self.client.force_authenticate(user=self.dept_staff)
        forward_res = self.client.post(
            f"/api/department-queue/{request_obj.id}/forward/",
            {"remarks": "Attempting to forward"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(forward_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Verify uploaded document
        uploaded_doc.verification_status = "VERIFIED"
        uploaded_doc.save()

        # Now are_documents_verified is TRUE (PAN was not uploaded, but Aadhaar satisfied the group)
        self.assertTrue(are_documents_verified(request_obj))
        forward_ok = self.client.post(
            f"/api/department-queue/{request_obj.id}/forward/",
            {"remarks": "Verified Aadhaar, moving to completion"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(forward_ok.status_code, status.HTTP_200_OK)

    # ------------------------------------------------------------------
    # 6. Backward Compatibility for Legacy Services
    # ------------------------------------------------------------------
    def test_legacy_service_without_groups_preserves_behavior(self):
        doc1 = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Mandatory Marksheet",
            is_mandatory=True,
        )
        doc2 = ServiceDocument.objects.create(
            service_id=self.service,
            document_name="Optional Profile",
            is_mandatory=False,
        )

        draft = self._create_draft_request()

        # Without doc1 -> Invalid
        self.assertFalse(validate_request_document_requirements(draft)["is_submission_valid"])

        # With doc1 -> Valid
        Document.objects.create(
            request_id=draft,
            service_document_id=doc1,
            file_path="requests/legacy/doc1.pdf",
            file_hash="h1",
            verification_status="PENDING",
        )
        self.assertTrue(validate_request_document_requirements(draft)["is_submission_valid"])
