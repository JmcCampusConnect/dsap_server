from django.db import transaction
from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.accounts.role_constants import Roles
from apps.departments.models import AcademicDepartment, ServiceDepartment
from apps.notifications.in_app_service import (
    mark_request_action_notifications_read,
    schedule_in_app_workflow_notification,
)
from apps.notifications.models import InAppNotification, InAppNotificationCategory
from apps.requests.models import Request
from apps.services.models import Service
from apps.students.models import Student
from apps.workflow.models import WorkflowHistory


class InAppNotificationTests(TestCase):
    def setUp(self):
        self.student_role = Role.objects.create(name=Roles.STUDENT)
        self.staff_role = Role.objects.create(name=Roles.SERVICE_DEPT_STAFF)
        self.department = ServiceDepartment.objects.create(
            code="INAPP-COE",
            name="Examinations Office",
        )
        self.academic_department = AcademicDepartment.objects.create(
            code="INAPP-MCA",
            stream="SFM",
            degree="PG",
            branch="Computer Applications",
        )
        self.student_user = User.objects.create(
            username="inapp-student",
            role_id=self.student_role,
        )
        self.other_student_user = User.objects.create(
            username="inapp-other",
            role_id=self.student_role,
        )
        self.staff_user = User.objects.create(
            username="inapp-staff",
            role_id=self.staff_role,
            service_department_id=self.department,
        )
        self.student = Student.objects.create(
            register_number="INAPP001",
            name="Inbox Student",
            user_id=self.student_user,
            academic_department_id=self.academic_department,
            mobile_number="5551234567",
        )
        self.other_student = Student.objects.create(
            register_number="INAPP002",
            name="Other Student",
            user_id=self.other_student_user,
            academic_department_id=self.academic_department,
            mobile_number="5557654321",
        )
        self.service = Service.objects.create(
            code="INAPP-SVC",
            name="Transcript",
            service_department_id=self.department,
        )
        self.request = Request.objects.create(
            request_number="INAPP202700001",
            student_id=self.student,
            service_id=self.service,
            current_status="RETURNED",
        )
        self.other_request = Request.objects.create(
            request_number="INAPP202700002",
            student_id=self.other_student,
            service_id=self.service,
            current_status="RETURNED",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.student_user)

    def create_notification(self, recipient, request_obj, **overrides):
        values = {
            "recipient_id": recipient,
            "request_id": request_obj,
            "event_identifier": f"manual:{request_obj.pk}:{recipient.pk}",
            "category": InAppNotificationCategory.DIRECT,
            "actor_name": "Examinations Office",
            "verb": "returned your request for correction",
            "title": "Correction required",
            "status_label": "Returned for correction",
            "message": "Please update your request.",
            "requires_action": True,
        }
        values.update(overrides)
        return InAppNotification.objects.create(**values)

    def create_history(self, request_obj=None):
        return WorkflowHistory.objects.create(
            request_id=request_obj or self.request,
            action_by_user_id=self.staff_user,
            action="RETURN",
            remarks="Please correct the document.",
        )

    def test_inbox_and_updates_are_scoped_to_the_authenticated_user(self):
        own_notification = self.create_notification(self.student_user, self.request)
        foreign_notification = self.create_notification(
            self.other_student_user,
            self.other_request,
        )

        response = self.client.get("/api/notifications/inbox/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], own_notification.pk)
        self.assertNotEqual(response.data["results"][0]["id"], foreign_notification.pk)

        forbidden_read = self.client.post(
            f"/api/notifications/inbox/{foreign_notification.pk}/read/"
        )
        self.assertEqual(forbidden_read.status_code, 404)

    def test_action_required_notifications_cannot_be_manually_marked_read(self):
        notification = self.create_notification(self.student_user, self.request)

        response = self.client.post(
            f"/api/notifications/inbox/{notification.pk}/read/"
        )

        self.assertEqual(response.status_code, 400)
        notification.refresh_from_db()
        self.assertIsNone(notification.read_at)

        mark_all = self.client.post("/api/notifications/inbox/mark-all-read/")
        self.assertEqual(mark_all.status_code, 200)
        self.assertEqual(mark_all.data["updated_count"], 0)
        self.assertEqual(mark_all.data["unread_count"], 1)

    def test_student_resubmission_marks_action_notifications_read(self):
        notification = self.create_notification(self.student_user, self.request)

        updated_count = mark_request_action_notifications_read(self.request)

        self.assertEqual(updated_count, 1)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)

    def test_submit_event_notifies_department_staff_without_email_templates(self):
        history = self.create_history()
        with self.captureOnCommitCallbacks(execute=True):
            schedule_in_app_workflow_notification(
                self.request,
                "SUBMITTED",
                history_obj=history,
            )

        self.assertTrue(
            InAppNotification.objects.filter(
                recipient_id=self.staff_user,
                event_identifier__contains=f"workflow:{history.pk}",
                title="Request submitted",
            ).exists()
        )
        self.assertTrue(
            InAppNotification.objects.filter(
                recipient_id=self.student_user,
                event_identifier__contains=f"workflow:{history.pk}",
                title="Request under verification",
            ).exists()
        )

    def test_payment_verified_notification_hides_default_offline_reason(self):
        history = WorkflowHistory.objects.create(
            request_id=self.request,
            action_by_user_id=self.staff_user,
            action="PAYMENT_CONFIRM",
            remarks="Offline payment verified.",
        )
        with self.captureOnCommitCallbacks(execute=True):
            schedule_in_app_workflow_notification(
                self.request,
                "PAYMENT_VERIFIED",
                history_obj=history,
            )

        notification = InAppNotification.objects.get(
            recipient_id=self.student_user,
        )
        self.assertNotIn("Reason:", notification.message)
        self.assertNotIn("Offline payment verified.", notification.message)

    def test_category_and_unread_filters(self):
        self.create_notification(
            self.student_user,
            self.request,
            category=InAppNotificationCategory.DIRECT,
        )
        update = self.create_notification(
            self.student_user,
            self.request,
            event_identifier="manual:update",
            category=InAppNotificationCategory.UPDATE,
            requires_action=False,
        )

        response = self.client.get(
            "/api/notifications/inbox/?category=UPDATE&unread=true"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], update.pk)

    def test_event_is_created_after_commit_and_duplicate_calls_are_idempotent(self):
        history = self.create_history()
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                schedule_in_app_workflow_notification(
                    self.request,
                    "RETURNED",
                    history_obj=history,
                )
                schedule_in_app_workflow_notification(
                    self.request,
                    "RETURNED",
                    history_obj=history,
                )
                self.assertFalse(InAppNotification.objects.exists())

        self.assertEqual(
            InAppNotification.objects.filter(
                recipient_id=self.student_user,
                event_identifier__contains=f"workflow:{history.pk}",
            ).count(),
            1,
        )

    def test_rolled_back_event_is_not_persisted(self):
        history = self.create_history()
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError):
                with transaction.atomic():
                    schedule_in_app_workflow_notification(
                        self.request,
                        "RETURNED",
                        history_obj=history,
                    )
                    raise RuntimeError("roll back event")

        self.assertFalse(
            InAppNotification.objects.filter(
                event_identifier__contains=f"workflow:{history.pk}",
            ).exists()
        )
