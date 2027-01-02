import hashlib

from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, MultiPartParser, JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounts.role_constants import Roles
from common.pagination import StandardPagination
from apps.documents.models import Document
from apps.documents.services import (
    build_document_file_response,
    collect_document_storage_paths,
    delete_document_files,
    delete_stored_file,
    save_request_document_file,
)
from apps.payments.models import Payment, PaymentStatuses
from apps.payments.serializers import PaymentDetailSerializer
from apps.payments.services import submit_request
from apps.requests.models import Request, RequestFieldValue
from apps.services.models import Service, ServiceDocument, ServiceField
from apps.workflow.constants import RequestStatuses, WorkflowStepKinds
from apps.services.document_validation import validate_request_document_requirements
from apps.workflow.models import WorkflowHistory

from .permissions import IsStudent, IsStudentOwner
from .serializers import (
    DocumentUploadSerializer,
    MyRequestDetailSerializer,
    MyRequestListSerializer,
    RequestCreateSerializer,
    RequestDocumentSerializer,
    RequestUpdateSerializer,
    WorkflowHistorySerializer,
)


class MyRequestViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Student-facing ViewSet for tracking service requests.
    Strictly enforces that authenticated students can only view their own requests.
    """

    permission_classes = [IsAuthenticated, IsStudent]
    pagination_class = StandardPagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        'request_number',
        'service_id__name',
        'service_id__code',
        'service_id__service_department_id__name',
    ]
    ordering_fields = ['created_at', 'submitted_at', 'request_number', 'current_status']
    ordering = ['-created_at', '-id']

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return MyRequestDetailSerializer
        return MyRequestListSerializer

    def get_queryset(self):
        user = self.request.user
        student = getattr(user, 'student', None)
        if not student:
            return Request.objects.none()

        qs = Request.objects.filter(student_id=student).select_related(
            'service_id',
            'service_id__service_department_id',
            'current_step_id',
            'current_step_id__responsible_role_id',
            'student_id',
            'payment',
        )

        status_param = self.request.query_params.get('status')
        if status_param and status_param.strip().upper() != 'ALL':
            qs = qs.filter(current_status__iexact=status_param.strip())

        department_id = self.request.query_params.get('department')
        if (
            user.role_name == Roles.STUDENT
            and department_id
            and department_id.isdigit()
        ):
            qs = qs.filter(
                service_id__service_department_id_id=int(department_id)
            )

        submitted_after = self.request.query_params.get('submitted_after')
        if submitted_after:
            parsed_after = parse_date(submitted_after)
            if not parsed_after:
                raise ValidationError(
                    {'submitted_after': 'Use a valid ISO date (YYYY-MM-DD).'}
                )
            qs = qs.filter(submitted_at__date__gte=parsed_after)

        submitted_before = self.request.query_params.get('submitted_before')
        if submitted_before:
            parsed_before = parse_date(submitted_before)
            if not parsed_before:
                raise ValidationError(
                    {'submitted_before': 'Use a valid ISO date (YYYY-MM-DD).'}
                )
            qs = qs.filter(submitted_at__date__lte=parsed_before)

        return qs

    @action(detail=False, methods=['get'], url_path=r'number/(?P<request_number>[^/]+)')
    def by_number(self, request, request_number=None):
        """Return the authenticated student's request by public request number."""
        request_obj = self.get_queryset().filter(
            request_number=request_number
        ).first()
        if request_obj is None:
            return Response(
                {'detail': 'Request not found or you do not have permission to view it.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(
            MyRequestDetailSerializer(request_obj, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['get'])
    def stats(self, request):
        """
        Return status counts for the currently authenticated student.
        """
        student = getattr(request.user, 'student', None)
        if not student:
            return Response(
                {
                    'total': 0,
                    'DRAFT': 0,
                    'PAYMENT_PENDING': 0,
                    'PAYMENT_ISSUE': 0,
                    'SUBMITTED': 0,
                    'VERIFIED': 0,
                    'PROCESSING': 0,
                    'COMPLETED': 0,
                    'ISSUED': 0,
                    'RETURNED': 0,
                }
            )

        status_counts = (
            Request.objects.filter(student_id=student)
            .values('current_status')
            .annotate(count=Count('id'))
        )

        counts_dict = {
            'DRAFT': 0,
            'PAYMENT_PENDING': 0,
            'PAYMENT_ISSUE': 0,
            'SUBMITTED': 0,
            'VERIFIED': 0,
            'PROCESSING': 0,
            'COMPLETED': 0,
            'ISSUED': 0,
            'RETURNED': 0,
        }

        total = 0
        for item in status_counts:
            st = item['current_status'].upper()
            c = item['count']
            total += c
            if st in counts_dict:
                counts_dict[st] = c
            else:
                counts_dict[st] = c

        counts_dict['total'] = total
        return Response(counts_dict, status=status.HTTP_200_OK)

    @action(detail=True, methods=['get'])
    def timeline(self, request, pk=None):
        """
        Return workflow history chronologically for the request.
        Strictly isolated to the student's own requests.
        """
        request_obj = self.get_object()

        histories = (
            WorkflowHistory.objects.filter(request_id=request_obj)
            .select_related(
                'step_id',
                'action_by_user_id',
                'action_by_user_id__role_id',
            )
            .order_by('action_at')
        )
        history_data = WorkflowHistorySerializer(histories, many=True).data

        timeline_items = []
        for h in history_data:
            timeline_items.append({
                'id': f"wf-{h['id']}",
                'type': 'WORKFLOW',
                'action': h['action'],
                'remarks': h['remarks'],
                'step_name': h['step_name'],
                'step_order': h['step_order'],
                'actor_name': h['actor_name'],
                'role': h['role'],
                'timestamp': h['action_at'],
            })

        timeline_items.sort(key=lambda x: str(x['timestamp'] or ''))

        return Response({
            'request_id': request_obj.id,
            'request_number': request_obj.request_number,
            'current_status': request_obj.current_status,
            'current_step': {
                'id': request_obj.current_step_id.id,
                'step_name': request_obj.current_step_id.step_name,
                'step_order': request_obj.current_step_id.step_order,
                'responsible_role': request_obj.current_step_id.responsible_role_id.name
                if request_obj.current_step_id and request_obj.current_step_id.responsible_role_id
                else None,
            }
            if request_obj.current_step_id
            else None,
            'history': history_data,
            'timeline': timeline_items,
        })

    @action(detail=True, methods=['get'])
    def documents(self, request, pk=None):
        """
        Return documents associated with the student's request.
        Strictly isolated to the student's own requests.
        """
        request_obj = self.get_object()
        documents = (
            Document.objects.filter(request_id=request_obj)
            .select_related('service_document_id')
            .order_by('id')
        )
        serializer = RequestDocumentSerializer(documents, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def _document_file_response(self, request_obj, doc_id, *, as_attachment):
        return build_document_file_response(
            request_obj, doc_id, as_attachment=as_attachment
        )

    @action(detail=True, methods=['get'], url_path=r'documents/(?P<doc_id>[0-9]+)/view')
    def view_document(self, request, pk=None, doc_id=None):
        request_obj = self.get_object()
        return self._document_file_response(request_obj, doc_id, as_attachment=False)

    @action(detail=True, methods=['get'], url_path=r'documents/(?P<doc_id>[0-9]+)/download')
    def download_document(self, request, pk=None, doc_id=None):
        request_obj = self.get_object()
        return self._document_file_response(request_obj, doc_id, as_attachment=True)
    
class StudentRequestViewSet(viewsets.GenericViewSet):
    """
    Student-facing write API for the request submission flow.

    Exposes create / update / retrieve / submit / document upload / document
    delete / payment retrieval. All actions are scoped to the authenticated
    student's own requests — cross-student access returns 404.
    """

    permission_classes = [IsAuthenticated, IsStudent, IsStudentOwner]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_queryset(self):
        student = getattr(self.request.user, 'student', None)
        if not student:
            return Request.objects.none()
        return Request.objects.filter(student_id=student).select_related(
            'service_id',
            'service_id__service_department_id',
            'current_step_id',
            'current_step_id__responsible_role_id',
            'payment',
        )

    def _serialize_detail(self, request_obj):
        return MyRequestDetailSerializer(request_obj, context={'request': self.request}).data

    # ------------------------------------------------------------------
    # POST /api/requests/
    # ------------------------------------------------------------------
    def create(self, request):
        serializer = RequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        service = Service.objects.select_related('service_department_id').get(
            pk=serializer.validated_data['service_id']
        )
        student = request.user.student
        dept_code = service.service_department_id.code if service.service_department_id else 'REQ'

        with transaction.atomic():
            request_number = Request.generate_request_number(dept_code)

            request_obj = Request.objects.create(
                request_number=request_number,
                student_id=student,
                service_id=service,
                current_status='DRAFT',
            )

            # Seed one empty field-value row per configured service field
            service_fields = list(ServiceField.objects.filter(service_id=service))
            RequestFieldValue.objects.bulk_create([
                RequestFieldValue(
                    request_id=request_obj,
                    field_id=sf,
                    field_value=None,
                )
                for sf in service_fields
            ])

            # Payment record is created immediately with the base fee; status stays PENDING
            Payment.objects.create(
                request_id=request_obj,
                amount=service.base_fee,
                payment_status=PaymentStatuses.PENDING,
            )

        return Response(self._serialize_detail(request_obj), status=status.HTTP_201_CREATED)

    # ------------------------------------------------------------------
    # GET /api/requests/{id}/
    # ------------------------------------------------------------------
    def retrieve(self, request, pk=None):
        request_obj = self.get_object()
        return Response(self._serialize_detail(request_obj), status=status.HTTP_200_OK)

    # ------------------------------------------------------------------
    # PUT /api/requests/{id}/  (draft only)
    # ------------------------------------------------------------------
    def update(self, request, pk=None):
        request_obj = self.get_object()
        if request_obj.current_status not in ('DRAFT', 'RETURNED'):
            return Response(
                {'detail': 'Only draft or returned requests can be modified.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = RequestUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        valid_field_ids = set(
            ServiceField.objects
            .filter(service_id=request_obj.service_id)
            .values_list('id', flat=True)
        )

        for item in serializer.validated_data['field_values']:
            fid = item['field_id']
            if fid not in valid_field_ids:
                raise ValidationError({
                    'field_values': f"Field {fid} does not belong to this service."
                })

        with transaction.atomic():
            for item in serializer.validated_data['field_values']:
                RequestFieldValue.objects.update_or_create(
                    request_id=request_obj,
                    field_id_id=item['field_id'],
                    defaults={'field_value': item.get('field_value')},
                )

        request_obj.refresh_from_db()
        return Response(self._serialize_detail(request_obj), status=status.HTTP_200_OK)

    # ------------------------------------------------------------------
    # POST /api/requests/{id}/submit/
    # ------------------------------------------------------------------
    @action(detail=True, methods=['post'], url_path='submit')
    def submit(self, request, pk=None):
        request_obj = self.get_object()
        if request_obj.current_status not in ('DRAFT', 'RETURNED'):
            return Response(
                {'detail': 'Only draft or returned requests can be submitted.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        service = request_obj.service_id
        errors = {}

        # 1) All required fields must have a non-empty value
        required_field_ids = set(
            ServiceField.objects
            .filter(service_id=service, is_required=True)
            .values_list('id', flat=True)
        )
        filled_field_ids = set(
            RequestFieldValue.objects
            .filter(request_id=request_obj, field_id_id__in=required_field_ids)
            .exclude(field_value__isnull=True)
            .exclude(field_value='')
            .values_list('field_id_id', flat=True)
        )
        missing_fields = required_field_ids - filled_field_ids
        if missing_fields:
            errors['missing_fields'] = list(
                ServiceField.objects
                .filter(id__in=missing_fields)
                .values_list('field_label', flat=True)
            )

        # 2) All mandatory and group-based documents must be uploaded
        doc_validation = validate_request_document_requirements(request_obj)
        if not doc_validation['is_submission_valid']:
            errors['missing_documents'] = doc_validation['missing_documents']
            if doc_validation['missing_groups']:
                errors['missing_groups'] = doc_validation['missing_groups']

        if errors:
            detail_parts = []
            if errors.get('missing_fields'):
                detail_parts.append(
                    f"Missing required fields: {', '.join(errors['missing_fields'])}."
                )
            if errors.get('missing_documents'):
                detail_parts.append(
                    f"Missing required documents: {'; '.join(errors['missing_documents'])}."
                )
            if detail_parts:
                errors['detail'] = " ".join(detail_parts)
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)

        if request_obj.current_status == 'RETURNED':
            return self._resubmit_returned(request_obj)

        payment = submit_request(
            request_obj,
            submitted_by=request.user,
            offline_payment_acknowledged=(
                request.data.get('offline_payment_acknowledged') is True
            ),
        )
        request_obj.refresh_from_db()
        department = service.service_department_id
        response_data = dict(self._serialize_detail(request_obj))
        response_data['submission'] = {
            'request_number': request_obj.request_number,
            'fee_amount': str(payment.amount),
            'payment_status': payment.payment_status,
            'department_name': department.name,
            'instructions': [
                'Collect the official physical challan from the department office.',
                'Complete the challan and pay the fee at the bank.',
                'Return the bank-stamped challan to the department office for verification.',
            ] if payment.amount > 0 else [],
        }
        return Response(response_data, status=status.HTTP_200_OK)

    def _resubmit_returned(self, request_obj):
        """Resubmit a RETURNED request to the step that returned it, without
        restarting the approval chain."""
        step = request_obj.current_step_id
        if step is None:
            return Response(
                {'detail': 'Returned request has no workflow step to resume.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if step.step_kind == WorkflowStepKinds.VERIFICATION:
            new_status = RequestStatuses.SUBMITTED
        elif step.step_kind == WorkflowStepKinds.ISSUANCE:
            new_status = RequestStatuses.COMPLETED
        else:
            new_status = RequestStatuses.PROCESSING

        with transaction.atomic():
            locked_request = Request.objects.select_for_update().get(pk=request_obj.pk)
            if locked_request.current_status != RequestStatuses.RETURNED:
                return Response(
                    {'detail': 'Only returned requests can be resubmitted.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            now = timezone.now()
            locked_request.current_status = new_status
            locked_request.submitted_at = now
            locked_request.save(
                update_fields=['current_status', 'submitted_at', 'updated_at']
            )
            history_entry = WorkflowHistory.objects.create(
                request_id=locked_request,
                step_id=step,
                action_by_user_id=self.request.user,
                action='SUBMIT',
                remarks='Application resubmitted after revision.',
            )

            from apps.notifications.in_app_service import (
                mark_request_action_notifications_read,
            )

            mark_request_action_notifications_read(locked_request, at=now)

            from apps.department_queue.notification_service import (
                send_workflow_notification,
            )
            from apps.workflow.constants import NotificationContentKeys

            send_workflow_notification(
                locked_request,
                NotificationContentKeys.RESUBMITTED,
                history_obj=history_entry,
                previous_status=RequestStatuses.RETURNED,
            )

        request_obj.refresh_from_db()
        return Response(self._serialize_detail(request_obj), status=status.HTTP_200_OK)

    # ------------------------------------------------------------------
    # POST /api/requests/{id}/documents/
    # ------------------------------------------------------------------
    @action(
        detail=True,
        methods=['post'],
        url_path='documents',
        parser_classes=[MultiPartParser, FormParser],
    )
    def upload_document(self, request, pk=None):
        request_obj = self.get_object()
        if not ServiceDocument.objects.filter(service_id=request_obj.service_id).exists():
            return Response(
                {'detail': 'This service does not require document uploads.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if request_obj.current_status not in ('DRAFT', 'RETURNED'):
            return Response(
                {'detail': 'Documents can only be uploaded to draft or returned requests.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = DocumentUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        upload = serializer.validated_data['file']
        service_document_id = serializer.validated_data['service_document_id']

        try:
            service_document = ServiceDocument.objects.get(
                pk=service_document_id,
                service_id=request_obj.service_id,
            )
        except ServiceDocument.DoesNotExist:
            return Response(
                {'service_document_id': 'Checklist item not found for this service.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        content = upload.read()
        file_hash = hashlib.sha256(content).hexdigest()
        file_path = save_request_document_file(request_obj, upload.name, content)

        try:
            document = Document.objects.create(
                request_id=request_obj,
                service_document_id=service_document,
                file_path=file_path,
                file_hash=file_hash,
                verification_status='PENDING',
            )
        except Exception:
            delete_stored_file(file_path)
            raise

        return Response(
            RequestDocumentSerializer(document).data,
            status=status.HTTP_201_CREATED,
        )

    # ------------------------------------------------------------------
    # PUT /api/requests/{id}/documents/{doc_id}/replace/
    # Atomically replace an existing document: store the new file, then
    # delete the old DB record + physical file. The old physical file is
    # removed only after the DB transaction commits.
    # ------------------------------------------------------------------
    @action(
        detail=True,
        methods=['put'],
        url_path=r'documents/(?P<doc_id>[0-9]+)/replace',
        parser_classes=[MultiPartParser, FormParser],
    )
    def replace_document(self, request, pk=None, doc_id=None):
        request_obj = self.get_object()
        if request_obj.current_status not in ('DRAFT', 'RETURNED'):
            return Response(
                {'detail': 'Documents can only be replaced on draft or returned requests.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = DocumentUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        upload = serializer.validated_data['file']

        content = upload.read()
        file_hash = hashlib.sha256(content).hexdigest()

        new_path = None
        new_document = None
        try:
            with transaction.atomic():
                locked_request = Request.objects.select_for_update().get(pk=request_obj.pk)
                if locked_request.current_status not in ('DRAFT', 'RETURNED'):
                    return Response(
                        {'detail': 'Documents can only be replaced on draft or returned requests.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                try:
                    document = Document.objects.select_for_update().get(
                        pk=doc_id, request_id=request_obj
                    )
                except Document.DoesNotExist:
                    return Response(
                        {'detail': 'Document not found for this request.'},
                        status=status.HTTP_404_NOT_FOUND,
                    )

                service_document = document.service_document_id
                document.request_id = locked_request
                old_paths = collect_document_storage_paths(document)

                # Store the new file first, then swap the DB record.
                new_path = save_request_document_file(
                    locked_request, upload.name, content
                )
                document.delete()
                new_document = Document.objects.create(
                    request_id=locked_request,
                    service_document_id=service_document,
                    file_path=new_path,
                    file_hash=file_hash,
                    verification_status='PENDING',
                )

                # Remove the old physical file only once the commit succeeds.
                transaction.on_commit(
                    lambda paths=old_paths: [delete_stored_file(p) for p in paths]
                )
        except Exception:
            # Roll back the DB changes and discard the freshly stored file so
            # the previous document (and its file) is never lost.
            if new_path:
                delete_stored_file(new_path)
            return Response(
                {'detail': 'Could not replace the document. Please try again.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            RequestDocumentSerializer(new_document).data,
            status=status.HTTP_200_OK,
        )

    # ------------------------------------------------------------------
    # DELETE /api/requests/{id}/documents/{doc_id}/
    # ------------------------------------------------------------------
    @action(
        detail=True,
        methods=['delete'],
        url_path=r'documents/(?P<doc_id>[0-9]+)',
    )
    def delete_document(self, request, pk=None, doc_id=None):
        request_obj = self.get_object()
        if request_obj.current_status not in ('DRAFT', 'RETURNED'):
            return Response(
                {'detail': 'Documents can only be removed from draft or returned requests.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            document = Document.objects.get(pk=doc_id, request_id=request_obj)
        except Document.DoesNotExist:
            return Response(status=status.HTTP_404_NOT_FOUND)

        # Remove the physical file; a storage failure must not block the DB cleanup
        document.request_id = request_obj
        delete_document_files(document)

        document.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ------------------------------------------------------------------
    # GET /api/requests/{id}/payment/
    # ------------------------------------------------------------------
    @action(detail=True, methods=['get'], url_path='payment')
    def payment(self, request, pk=None):
        request_obj = self.get_object()
        payment = Payment.objects.filter(request_id=request_obj).first()
        if not payment:
            return Response(
                {'detail': 'No payment record for this request.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(PaymentDetailSerializer(payment).data, status=status.HTTP_200_OK)
