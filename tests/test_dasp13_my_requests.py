from datetime import datetime, timezone as dt_timezone

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from apps.accounts.models import User
from apps.requests.models import Request


class MyRequestsEndpointTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Run all prerequisite seeders in order
        from seeders.runner import SEEDERS, run_seeder
        for s in SEEDERS:
            run_seeder(s)
        # No seeder creates student 24MCA057, request REQ-2026-0099, or a
        # seventh (REJECTED) request for 24MCA066 that this suite expects;
        # create those fixtures here so it runs on a fresh test database.
        run_seeder("request_seeder")
        from django.contrib.auth.hashers import make_password

        from apps.services.models import Service
        from apps.students.models import Student

        student_66 = Student.objects.get(register_number="24MCA066")
        user_57, _ = User.objects.get_or_create(
            username="24MCA057",
            defaults={
                "email": "student057@example.com",
                "password_hash": make_password("jmc"),
                "role_id": student_66.user_id.role_id,
                "is_active": True,
            },
        )
        student_57, _ = Student.objects.get_or_create(
            register_number="24MCA057",
            defaults={
                "name": "Second Test Student",
                "user_id": user_57,
                "academic_department_id": student_66.academic_department_id,
                "mobile_number": "9000000000",
            },
        )
        service = Service.objects.get(code="COE-001")
        Request.objects.get_or_create(
            request_number="REQ-2026-0099",
            defaults={"student_id": student_57, "service_id": service, "current_status": "SUBMITTED"},
        )
        Request.objects.get_or_create(
            request_number="REQ-2026-0007",
            defaults={"student_id": student_66, "service_id": service, "current_status": "REJECTED"},
        )

    def setUp(self):
        self.client = APIClient()
        self.student_user_66 = User.objects.get(username="24MCA066")
        self.student_user_57 = User.objects.get(username="24MCA057")
        self.staff_user = User.objects.get(username="COE_STAFF")

    def test_list_requests_authenticated_student(self):
        self.client.force_authenticate(user=self.student_user_66)
        response = self.client.get("/api/requests/my/", HTTP_HOST="localhost")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get("results", response.data)
        self.assertEqual(len(results), 7)
        # Ensure requests belong only to student 66
        req_numbers = [r["request_number"] for r in results]
        self.assertIn("REQ-2026-0001", req_numbers)
        self.assertNotIn("REQ-2026-0099", req_numbers)

    def test_stats_counts(self):
        self.client.force_authenticate(user=self.student_user_66)
        response = self.client.get("/api/requests/my/stats/", HTTP_HOST="localhost")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total"], 7)
        self.assertEqual(response.data["DRAFT"], 1)
        self.assertEqual(response.data["SUBMITTED"], 2)
        self.assertEqual(response.data["VERIFIED"], 0)
        self.assertEqual(response.data["PROCESSING"], 0)
        self.assertEqual(response.data["COMPLETED"], 1)
        self.assertEqual(response.data["ISSUED"], 1)
        self.assertEqual(response.data["REJECTED"], 1)
        self.assertEqual(response.data["RETURNED"], 1)

    def test_status_filtering(self):
        self.client.force_authenticate(user=self.student_user_66)
        response = self.client.get("/api/requests/my/?status=SUBMITTED", HTTP_HOST="localhost")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get("results", response.data)
        self.assertEqual(len(results), 2)
        self.assertIn("REQ-2026-0001", [request["request_number"] for request in results])

    def test_search_by_request_number(self):
        self.client.force_authenticate(user=self.student_user_66)
        response = self.client.get("/api/requests/my/?search=0004", HTTP_HOST="localhost")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get("results", response.data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["request_number"], "REQ-2026-0004")

    def test_submitted_date_filtering(self):
        self.client.force_authenticate(user=self.student_user_66)
        requests = list(
            Request.objects.filter(student_id__user_id=self.student_user_66).order_by("id")[:2]
        )
        self.assertEqual(len(requests), 2)

        Request.objects.filter(student_id__user_id=self.student_user_66).update(
            submitted_at=None
        )
        requests[0].submitted_at = datetime(2026, 1, 5, 12, tzinfo=dt_timezone.utc)
        requests[0].save(update_fields=["submitted_at"])
        requests[1].submitted_at = datetime(2026, 2, 5, 12, tzinfo=dt_timezone.utc)
        requests[1].save(update_fields=["submitted_at"])

        response = self.client.get(
            "/api/requests/my/?submitted_after=2026-01-05&submitted_before=2026-01-05",
            HTTP_HOST="localhost",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get("results", response.data)
        self.assertEqual([item["id"] for item in results], [requests[0].id])

        invalid_response = self.client.get(
            "/api/requests/my/?submitted_after=not-a-date",
            HTTP_HOST="localhost",
        )
        self.assertEqual(invalid_response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_request_detail(self):
        self.client.force_authenticate(user=self.student_user_66)
        req = Request.objects.get(request_number="REQ-2026-0001")
        response = self.client.get(f"/api/requests/my/{req.id}/", HTTP_HOST="localhost")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data
        self.assertEqual(data["request_number"], "REQ-2026-0001")
        self.assertEqual(data["current_status"], "SUBMITTED")
        self.assertEqual(data["service"]["name"], "Transcript Certificate")
        self.assertIsNotNone(data["current_step"])
        self.assertEqual(data["assigned_role"], "SERVICE_DEPT_STAFF")
        self.assertGreater(len(data["form_data"]), 0)
        self.assertGreater(len(data["documents"]), 0)
        self.assertGreater(len(data["timeline"]), 0)

    def test_request_timeline(self):
        self.client.force_authenticate(user=self.student_user_66)
        req = Request.objects.get(request_number="REQ-2026-0001")
        response = self.client.get(f"/api/requests/my/{req.id}/timeline/", HTTP_HOST="localhost")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("timeline", response.data)
        self.assertIn("history", response.data)
        self.assertNotIn("notifications", response.data)
        # Verify chronological ordering of action_at in history
        history = response.data["history"]
        timestamps = [h["action_at"] for h in history]
        self.assertEqual(timestamps, sorted(timestamps))

    def test_request_documents(self):
        self.client.force_authenticate(user=self.student_user_66)
        req = Request.objects.get(request_number="REQ-2026-0001")
        response = self.client.get(f"/api/requests/my/{req.id}/documents/", HTTP_HOST="localhost")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)
        doc_names = [d["document_name"] for d in response.data]
        self.assertIn("Copy of Consolidated Mark Statement", doc_names)

    def test_student_data_isolation(self):
        """Ensure student A cannot access student B's requests by ID."""
        self.client.force_authenticate(user=self.student_user_66)
        req_57 = Request.objects.get(request_number="REQ-2026-0099")

        # Detail endpoint isolation
        res_detail = self.client.get(f"/api/requests/my/{req_57.id}/", HTTP_HOST="localhost")
        self.assertEqual(res_detail.status_code, status.HTTP_404_NOT_FOUND)

        # Timeline endpoint isolation
        res_tl = self.client.get(f"/api/requests/my/{req_57.id}/timeline/", HTTP_HOST="localhost")
        self.assertEqual(res_tl.status_code, status.HTTP_404_NOT_FOUND)

        # Documents endpoint isolation
        res_docs = self.client.get(f"/api/requests/my/{req_57.id}/documents/", HTTP_HOST="localhost")
        self.assertEqual(res_docs.status_code, status.HTTP_404_NOT_FOUND)

    def test_non_student_forbidden(self):
        self.client.force_authenticate(user=self.staff_user)
        response = self.client.get("/api/requests/my/", HTTP_HOST="localhost")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_unauthenticated_unauthorized(self):
        self.client.force_authenticate(user=None)
        response = self.client.get("/api/requests/my/", HTTP_HOST="localhost")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
