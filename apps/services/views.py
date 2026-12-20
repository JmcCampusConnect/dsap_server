from rest_framework import viewsets, status, serializers
from rest_framework.viewsets import GenericViewSet
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.exceptions import PermissionDenied, NotFound
from django.db.models import Q, Count
from django.shortcuts import get_object_or_404

from apps.audit.models import AuditLog
from apps.services.models import Service, ServiceField, ServiceDocument, ServiceFeeComponent
from apps.departments.models import ServiceDepartment
from apps.accounts.models import Role
from apps.accounts.role_constants import Roles
from apps.accounts.permissions import (
    IsSystemAdmin,
    IsServiceDeptAdmin,
    IsServiceDeptStaff,
    IsOwnServiceDepartment,
)
from apps.workflow.constants import ALLOWED_ACTION_CHOICES
from apps.services.serializers import (
    ServiceSerializer, 
    ServiceFieldSerializer, 
    ServiceDocumentSerializer,
    ServiceFeeComponentSerializer,
    ServiceDetailSerializer,
    ServiceDirectoryDepartmentSerializer,
    ServiceDirectoryServiceSerializer,
    ServiceDepartmentWithCountSerializer,
)
from common.pagination import StandardPagination


class ServiceViewSet(viewsets.ModelViewSet):
    """
    CRUD for services.

    list / retrieve        -> any authenticated user (AllowAny for dev)
    create / update        -> system_admin / service_dept_admin
    destroy (soft-delete)  -> toggles status (True <-> False)
    options_list           -> dropdown data for forms
    public_list            -> public directory (active services only)
    """

    serializer_class = ServiceSerializer
    pagination_class = StandardPagination
    ordering_fields = ["code", "name", "status", "created_at", "service_department_id__name"]
    ordering = ["-created_at", "-id"]
    
    # Actions that must remain publicly accessible (student-facing directory)
    PUBLIC_ACTIONS = {
        "public_list",
        "directory",
        "detail_with_fields",
        "department_list",
        "search",
        "filter_by_department",
    }

    # ── Permissions ──────────────────────────────────────────────
    def get_permissions(self):
        if self.action in self.PUBLIC_ACTIONS:
            return [AllowAny()]
        if self.action in {"create", "update", "partial_update", "destroy"}:
            return [
                IsAuthenticated(),
                (IsSystemAdmin | IsServiceDeptAdmin)(),
                IsOwnServiceDepartment(),
            ]
        # list / retrieve / options_list
        return [
            IsAuthenticated(),
            (IsSystemAdmin | IsServiceDeptAdmin | IsServiceDeptStaff)(),
            IsOwnServiceDepartment(),
        ]

    # ── QuerySet ─────────────────────────────────────────────────
    def get_queryset(self):
        qs = Service.objects.select_related("service_department_id").order_by(
            "-created_at"
        )
        
        # Department scoping for non-system-admin roles
        user = self.request.user
        if user.is_authenticated and not user.is_system_admin():
            dept_id = getattr(user.service_department_id, "id", None) if user.service_department_id else None
            if not dept_id:
                return qs.none()
            qs = qs.filter(service_department_id=dept_id)

        search = self.request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(code__icontains=search)
                | Q(name__icontains=search)
                | Q(service_department_id__name__icontains=search)
            )

        status_filter = self.request.query_params.get("status", "").strip()
        if status_filter:
            if status_filter.lower() in ("true", "1", "active"):
                qs = qs.filter(status=True)
            elif status_filter.lower() in ("false", "0", "inactive"):
                qs = qs.filter(status=False)

        dept_filter = (
            self.request.query_params.get("service_department_id") or 
            self.request.query_params.get("department") or ""
        ).strip()
        if dept_filter:
            if user.is_authenticated and not user.is_system_admin():
                dept_id = getattr(user.service_department_id, "id", None) if user.service_department_id else None
                if str(dept_filter) != str(dept_id):
                    return qs.none()
            qs = qs.filter(service_department_id=dept_filter)

        code_filter = self.request.query_params.get("code", "").strip()
        if code_filter:
            qs = qs.filter(code__icontains=code_filter)

        name_filter = self.request.query_params.get("name", "").strip()
        if name_filter:
            qs = qs.filter(name__icontains=name_filter)

        return qs

    # ── Create (auto-generate code) ──────────────────────────────
    def perform_create(self, serializer):
        user = self.request.user

        # Dept Admin is scoped strictly to their own department
        if not user.is_system_admin():
            user_dept = user.service_department_id
            if not user_dept:
                raise PermissionDenied("You are not assigned to any service department.")
            dept = user_dept
        else:
            dept = serializer.validated_data["service_department_id"]

        prefix = dept.code
        existing_codes = (
            Service.objects.filter(code__startswith=f"{prefix}-")
            .values_list("code", flat=True)
        )
        max_seq = 0
        for c in existing_codes:
            try:
                seq = int(c.split("-")[-1])
                if seq > max_seq:
                    max_seq = seq
            except (ValueError, IndexError):
                pass

        code = f"{prefix}-{str(max_seq + 1).zfill(3)}"
        instance = serializer.save(service_department_id=dept, code=code, status=True)
        AuditLog.log(
            request=self.request,
            action="CREATE",
            obj=instance,
            changes=self.get_serializer(instance).data,
        )

    def perform_update(self, serializer):
        old_data = self.get_serializer(serializer.instance).data
        updated_instance = serializer.save()
        new_data = self.get_serializer(updated_instance).data
        changes = {}
        status_changed = False
        old_status = old_data.get('status')
        new_status = new_data.get('status')
        
        for key, new_value in new_data.items():
            old_value = old_data.get(key)
            if old_value != new_value:
                changes[key] = {"old": old_value, "new": new_value}
                if key == 'status':
                    status_changed = True
        
        # Log as ACTIVATE or DEACTIVATE if only status is changing
        if status_changed and len(changes) == 1:
            if old_status is True and new_status is False:
                action = "DEACTIVATE"
            elif old_status is False and new_status is True:
                action = "ACTIVATE"
            else:
                action = "UPDATE"
        else:
            action = "UPDATE"
        
        AuditLog.log(
            request=self.request,
            action=action,
            obj=updated_instance,
            changes=changes,
        )

    # ── Soft-delete (toggle ACTIVE <-> INACTIVE) ─────────────────
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        old_status = instance.status
        instance.status = not instance.status
        action = "ACTIVATE" if instance.status else "DEACTIVATE"
        instance.save(update_fields=['status', 'updated_at'])
        AuditLog.log(
            request=request,
            action=action,
            obj=instance,
            changes={"status": {"old": old_status, "new": instance.status}},
        )
        return Response(ServiceSerializer(instance).data)

    # ── Dropdown options ─────────────────────────────────────────
    @action(detail=False, methods=["get"], url_path="options")
    def options_list(self, request):
        user = request.user
        if user.is_authenticated and not user.is_system_admin():
            user_dept_id = getattr(user.service_department_id, "id", None) if user.service_department_id else None
            departments = (
                ServiceDepartment.objects.filter(id=user_dept_id, is_active=True)
                if user_dept_id
                else ServiceDepartment.objects.none()
            )
            dept_services = Service.objects.filter(service_department_id=user_dept_id) if user_dept_id else Service.objects.none()
            codes = dept_services.values_list('code', flat=True).distinct().order_by('code')
            names = dept_services.values_list('name', flat=True).distinct().order_by('name')
        else:
            departments = ServiceDepartment.objects.filter(is_active=True).order_by("name")
            codes = Service.objects.values_list('code', flat=True).distinct().order_by('code')
            names = Service.objects.values_list('name', flat=True).distinct().order_by('name')

        dept_options = [
            {"value": str(dept.id), "label": dept.name} for dept in departments
        ]
        status_options = [
            {"value": "true", "label": "Active"},
            {"value": "false", "label": "Inactive"},
        ]
        
        code_options = [{"value": c, "label": c} for c in codes if c]
        name_options = [{"value": n, "label": n} for n in names if n]

        roles = Role.objects.filter(name__in=Roles.all()).order_by("name")
        role_options = [
            {
                "value": str(r.id),
                "label": r.name,
                "name": r.name,
                "description": r.description,
            }
            for r in roles
        ]

        allowed_action_options = [
            {"value": code, "label": label} for code, label in ALLOWED_ACTION_CHOICES
        ]
        
        return Response({
            "departments": dept_options, 
            "statuses": status_options,
            "codes": code_options,
            "names": name_options,
            "roles": role_options,
            "allowed_actions": allowed_action_options,
        })

    # ── Public directory (active only) ───────────────────────────
    @action(detail=False, methods=["get"], url_path="public") 
    def public_list(self, request):
        qs = (
            Service.objects.select_related("service_department_id")
            .filter(status=True)
            .order_by("service_department__name", "code")
        )
        serializer = ServiceSerializer(qs, many=True)
        return Response(serializer.data)
    
    # -------- public directory endpoints --------
    @action(detail=False, methods=['get'], url_path='directory')
    def directory(self, request):
        """
        List all enabled services grouped by department.
        """
        departments = ServiceDepartment.objects.filter(
            is_active=True,
            service__status=True,
        ).distinct().order_by('name')
        serializer = ServiceDirectoryDepartmentSerializer(departments, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'], url_path='detail')
    def detail_with_fields(self, request, pk=None):
        """
        Get full service detail with fields and documents.
        Only if service is ENABLED (status=True).
        """
        service = self.get_queryset().filter(pk=pk, status=True).first()
        if not service:
            return Response(
                {'detail': 'Service not found or not enabled.'},
                status=status.HTTP_404_NOT_FOUND
            )
        serializer = ServiceDetailSerializer(service)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='departments')
    def department_list(self, request):
        """
        List departments with count of enabled services.
        """
        departments = ServiceDepartment.objects.annotate(
            service_count=Count('service', filter=Q(service__status=True))
        ).filter(is_active=True, service_count__gt=0).order_by('name')
        serializer = ServiceDepartmentWithCountSerializer(departments, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='search')
    def search(self, request):
        """
        Search enabled services by query string (q).
        Searches in name, code, and description (if available).
        """
        query = request.query_params.get('q', '').strip()
        if not query:
            return Response(
                {'detail': 'Please provide a search query using ?q='},
                status=status.HTTP_400_BAD_REQUEST
            )
        services = Service.objects.filter(status=True)
        # Use Q to search in name, code, and description (if field exists)
        q_objects = Q(name__icontains=query) | Q(code__icontains=query)
        if hasattr(Service, 'description'):
            q_objects |= Q(description__icontains=query)
        services = services.filter(q_objects).order_by('name')
        serializer = ServiceSerializer(services, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='filter')
    def filter_by_department(self, request):
        """
        Filter enabled services by department ID.
        """
        dept_id = request.query_params.get('department', '').strip()
        if not dept_id:
            return Response(
                {'detail': 'Please provide department ID using ?department='},
                status=status.HTTP_400_BAD_REQUEST
            )
        try:
            dept_id = int(dept_id)
        except ValueError:
            return Response(
                {'detail': 'Invalid department ID.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        services = Service.objects.filter(
            status=True,
            service_department_id=dept_id
        ).order_by('name')
        serializer = ServiceSerializer(services, many=True)
        return Response(serializer.data)


class ServiceFieldViewSet(viewsets.ModelViewSet):
    """
    CRUD for service fields (Admin only).
    Routes are nested under /api/services/{service_id}/fields/
    """
    serializer_class = ServiceFieldSerializer
    pagination_class = StandardPagination
    ordering_fields = ["display_order", "id", "field_label", "field_type", "is_required"]
    ordering = ["display_order", "id"]

    def get_permissions(self):
        if self.action in {"create", "update", "partial_update", "destroy", "reorder"}:
            return [IsAuthenticated(), (IsSystemAdmin | IsServiceDeptAdmin)()]
        # list / retrieve
        return [
            IsAuthenticated(),
            (IsSystemAdmin | IsServiceDeptAdmin | IsServiceDeptStaff)(),
        ]

    def _get_and_authorize_service(self, service_id, require_write=False):
        service = get_object_or_404(Service, id=service_id)
        user = self.request.user
        if user.is_authenticated and not user.is_system_admin():
            user_dept_id = getattr(user.service_department_id, "id", None) if user.service_department_id else None
            if not user_dept_id or service.service_department_id_id != user_dept_id:
                raise NotFound("Service not found.")
        if require_write and not (user.is_system_admin() or user.has_role(Roles.SERVICE_DEPT_ADMIN)):
            raise PermissionDenied("You do not have permission to modify fields for this service.")
        return service

    def get_queryset(self):
        """Get fields for a specific service"""
        service_id = self.kwargs.get("service_id")
        if not service_id:
            return ServiceField.objects.none()
        self._get_and_authorize_service(service_id, require_write=False)
        user = self.request.user
        qs = ServiceField.objects.filter(service_id=service_id).select_related("service_id")
        if user.is_authenticated and not user.is_system_admin():
            user_dept_id = getattr(user.service_department_id, "id", None) if user.service_department_id else None
            if not user_dept_id:
                return ServiceField.objects.none()
            qs = qs.filter(service_id__service_department_id=user_dept_id)
        return qs.order_by("display_order", "id")

    def perform_create(self, serializer):
        """Create a new field with auto-incrementing display_order"""
        service_id = self.kwargs.get("service_id")
        service = self._get_and_authorize_service(service_id, require_write=True)
        
        # Calculate next display order if not provided
        display_order = serializer.validated_data.get("display_order", 0)
        if display_order == 0:
            last_field = ServiceField.objects.filter(service_id=service_id).order_by("-display_order").first()
            display_order = (last_field.display_order + 1) if last_field else 1
        
        instance = serializer.save(service_id=service, display_order=display_order)
        AuditLog.log(
            request=self.request,
            action="CREATE",
            obj=instance,
            changes=self.get_serializer(instance).data,
        )

    def perform_update(self, serializer):
        service_id = self.kwargs.get("service_id")
        self._get_and_authorize_service(service_id, require_write=True)
        instance = self.get_object()
        old_data = self.get_serializer(instance).data
        updated_instance = serializer.save()
        new_data = self.get_serializer(updated_instance).data
        changes = {}
        for key, new_value in new_data.items():
            old_value = old_data.get(key)
            if old_value != new_value:
                changes[key] = {"old": old_value, "new": new_value}
        AuditLog.log(
            request=self.request,
            action="UPDATE",
            obj=updated_instance,
            changes=changes,
        )

    def destroy(self, request, *args, **kwargs):
        service_id = self.kwargs.get("service_id")
        self._get_and_authorize_service(service_id, require_write=True)
        instance = self.get_object()
        if str(instance.service_id_id) != str(service_id):
            return Response(
                {"detail": "Field does not belong to this service"},
                status=status.HTTP_404_NOT_FOUND
            )
        object_id = instance.id
        snapshot = self.get_serializer(instance).data
        instance.delete()
        AuditLog.log(
            request=request,
            action="DELETE",
            obj=instance,
            object_id=object_id,
            changes=snapshot,
        )
        return Response(
            {"detail": "Field deleted successfully"},
            status=status.HTTP_204_NO_CONTENT
        )

    @action(detail=False, methods=["patch"], url_path="reorder")
    def reorder(self, request, service_id=None):
        """
        Expects a list of objects with { id: <int>, display_order: <int> }
        """
        self._get_and_authorize_service(service_id, require_write=True)
        fields_data = request.data
        if not isinstance(fields_data, list):
            return Response(
                {"detail": "Expected a list of field orders"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        updated_fields = []
        errors = []
        
        for item in fields_data:
            field_id = item.get("id")
            display_order = item.get("display_order")
            
            if field_id is None or display_order is None:
                errors.append(f"Missing id or display_order for item: {item}")
                continue
                
            try:
                field = ServiceField.objects.get(id=field_id, service_id=service_id)
                field.display_order = display_order
                updated_fields.append(field)
            except ServiceField.DoesNotExist:
                errors.append(f"Field with id {field_id} not found in this service")
                continue
        
        if errors:
            return Response(
                {"detail": "Some fields could not be updated", "errors": errors},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Bulk update
        if updated_fields:
            ServiceField.objects.bulk_update(updated_fields, ["display_order"])
            AuditLog.log(
                request=request,
                action="UPDATE",
                app_label="services",
                model_name="ServiceField",
                changes={"reorder": fields_data},
            )
            
        return Response(
            {"detail": "Reordered successfully", "updated": len(updated_fields)},
            status=status.HTTP_200_OK
        )


class ServiceFeeComponentViewSet(viewsets.ModelViewSet):
    serializer_class = ServiceFeeComponentSerializer
    pagination_class = None

    WRITE_ACTIONS = {"create", "update", "partial_update", "destroy"}

    def get_permissions(self):
        if self.action in self.WRITE_ACTIONS:
            return [IsAuthenticated(), (IsSystemAdmin | IsServiceDeptAdmin)()]
        return [
            IsAuthenticated(),
            (IsSystemAdmin | IsServiceDeptAdmin | IsServiceDeptStaff)(),
        ]

    def _get_and_authorize_service(self, service_id, require_write=False):
        service = get_object_or_404(Service, id=service_id)
        user = self.request.user
        if user.is_authenticated and not user.is_system_admin():
            user_dept_id = (
                getattr(user.service_department_id, "id", None)
                if user.service_department_id
                else None
            )
            if not user_dept_id or service.service_department_id_id != user_dept_id:
                raise NotFound("Service not found.")
        if require_write and not (
            user.is_system_admin() or user.has_role(Roles.SERVICE_DEPT_ADMIN)
        ):
            raise PermissionDenied(
                "You do not have permission to modify fee components for this service."
            )
        return service

    def get_serializer_context(self):
        context = super().get_serializer_context()
        service_id = self.kwargs.get("service_id")
        if service_id is not None:
            context["service"] = self._get_and_authorize_service(
                service_id,
                require_write=self.action in self.WRITE_ACTIONS,
            )
        return context

    def get_queryset(self):
        service_id = self.kwargs.get("service_id")
        if not service_id:
            return ServiceFeeComponent.objects.none()
        self._get_and_authorize_service(service_id)
        queryset = ServiceFeeComponent.objects.filter(
            service_id=service_id
        ).select_related("service_id", "quantity_field_id")
        user = self.request.user
        if user.is_authenticated and not user.is_system_admin():
            user_dept_id = (
                getattr(user.service_department_id, "id", None)
                if user.service_department_id
                else None
            )
            if not user_dept_id:
                return ServiceFeeComponent.objects.none()
            queryset = queryset.filter(service_id__service_department_id=user_dept_id)
        return queryset.order_by("display_order", "id")

    def perform_create(self, serializer):
        service = self._get_and_authorize_service(
            self.kwargs["service_id"],
            require_write=True,
        )
        display_order = serializer.validated_data.get("display_order", 0)
        if display_order == 0:
            last_component = (
                ServiceFeeComponent.objects.filter(service_id=service)
                .order_by("-display_order")
                .first()
            )
            display_order = last_component.display_order + 1 if last_component else 1
        instance = serializer.save(service_id=service, display_order=display_order)
        AuditLog.log(
            request=self.request,
            action="CREATE",
            obj=instance,
            changes=self.get_serializer(instance).data,
        )

    def perform_update(self, serializer):
        self._get_and_authorize_service(
            self.kwargs["service_id"],
            require_write=True,
        )
        instance = self.get_object()
        old_data = self.get_serializer(instance).data
        updated_instance = serializer.save()
        new_data = self.get_serializer(updated_instance).data
        changes = {
            key: {"old": old_data.get(key), "new": value}
            for key, value in new_data.items()
            if old_data.get(key) != value
        }
        AuditLog.log(
            request=self.request,
            action="UPDATE",
            obj=updated_instance,
            changes=changes,
        )

    def destroy(self, request, *args, **kwargs):
        self._get_and_authorize_service(
            self.kwargs["service_id"],
            require_write=True,
        )
        instance = self.get_object()
        object_id = instance.id
        snapshot = self.get_serializer(instance).data
        instance.delete()
        AuditLog.log(
            request=request,
            action="DELETE",
            obj=instance,
            object_id=object_id,
            changes=snapshot,
        )
        return Response(
            {"detail": "Fee component deleted successfully"},
            status=status.HTTP_204_NO_CONTENT,
        )


class ServiceDocumentViewSet(viewsets.ModelViewSet):
    """
    CRUD for service documents.
    Nested under /api/services/<service_id>/documents/
    """
    serializer_class = ServiceDocumentSerializer
    pagination_class = None

    def get_permissions(self):
        if self.action in {"create", "update", "partial_update", "destroy"}:
            return [IsAuthenticated(), (IsSystemAdmin | IsServiceDeptAdmin)()]
        # list / retrieve
        return [
            IsAuthenticated(),
            (IsSystemAdmin | IsServiceDeptAdmin | IsServiceDeptStaff)(),
        ]

    def _get_and_authorize_service(self, service_id, require_write=False):
        service = get_object_or_404(Service, id=service_id)
        user = self.request.user
        if user.is_authenticated and not user.is_system_admin():
            user_dept_id = getattr(user.service_department_id, "id", None) if user.service_department_id else None
            if not user_dept_id or service.service_department_id_id != user_dept_id:
                raise NotFound("Service not found.")
        if require_write and not (user.is_system_admin() or user.has_role(Roles.SERVICE_DEPT_ADMIN)):
            raise PermissionDenied("You do not have permission to modify documents for this service.")
        return service

    def get_queryset(self):
        """Get documents for a specific service"""
        service_id = self.kwargs.get("service_id")
        if not service_id:
            return ServiceDocument.objects.none()
        self._get_and_authorize_service(service_id, require_write=False)
        user = self.request.user
        qs = ServiceDocument.objects.filter(service_id=service_id).select_related("service_id")
        if user.is_authenticated and not user.is_system_admin():
            user_dept_id = getattr(user.service_department_id, "id", None) if user.service_department_id else None
            if not user_dept_id:
                return ServiceDocument.objects.none()
            qs = qs.filter(service_id__service_department_id=user_dept_id)
        return qs.order_by("created_at")

    def perform_create(self, serializer):
        """Create a new document for a service"""
        service_id = self.kwargs.get("service_id")
        service = self._get_and_authorize_service(service_id, require_write=True)
        instance = serializer.save(service_id=service)
        AuditLog.log(
            request=self.request,
            action="CREATE",
            obj=instance,
            changes=self.get_serializer(instance).data,
        )

    def perform_update(self, serializer):
        """Update a document"""
        service_id = self.kwargs.get("service_id")
        self._get_and_authorize_service(service_id, require_write=True)
        instance = self.get_object()
        if str(instance.service_id_id) != str(service_id):
            raise serializers.ValidationError(
                "Document does not belong to this service"
            )
        old_data = self.get_serializer(instance).data
        updated_instance = serializer.save()
        new_data = self.get_serializer(updated_instance).data
        changes = {}
        for key, new_value in new_data.items():
            old_value = old_data.get(key)
            if old_value != new_value:
                changes[key] = {"old": old_value, "new": new_value}
        AuditLog.log(
            request=self.request,
            action="UPDATE",
            obj=updated_instance,
            changes=changes,
        )

    def destroy(self, request, *args, **kwargs):
        """Delete a document"""
        service_id = self.kwargs.get("service_id")
        self._get_and_authorize_service(service_id, require_write=True)
        instance = self.get_object()
        
        # Ensure the document belongs to the correct service
        if str(instance.service_id_id) != str(service_id):
            return Response(
                {"detail": "Document does not belong to this service"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        object_id = instance.id
        snapshot = self.get_serializer(instance).data
        instance.delete()
        AuditLog.log(
            request=request,
            action="DELETE",
            obj=instance,
            object_id=object_id,
            changes=snapshot,
        )
        return Response(
            {"detail": "Document deleted successfully"},
            status=status.HTTP_204_NO_CONTENT
        )
        
class ServiceDirectoryViewSet(GenericViewSet):
    """
    Public service directory endpoints.
    Only returns services with status = True.
    """
    permission_classes = [AllowAny]
    serializer_class = ServiceSerializer

    def get_queryset(self):
        return Service.objects.filter(status=True).select_related(
            'service_department_id'
        ).annotate(document_count=Count('servicedocument'))

    @action(detail=False, methods=['get'], url_path='')
    def list_directory(self, request):
        """
        GET /api/service-directory/ - List all enabled services grouped by department.
        """
        departments = ServiceDepartment.objects.filter(
            is_active=True,
            service__status=True,
        ).distinct().order_by('name')
        serializer = ServiceDirectoryDepartmentSerializer(departments, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'], url_path='detail')
    def detail_with_fields(self, request, pk=None):
        """
        GET /api/service-directory/{service_id}/ - Get service detail with fields/documents.
        """
        try:
            service = self.get_queryset().get(pk=pk)
        except Service.DoesNotExist:
            return Response(
                {'detail': 'Service not found or not enabled.'},
                status=status.HTTP_404_NOT_FOUND
            )
        serializer = ServiceDetailSerializer(service)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='departments')
    def department_list(self, request):
        """
        GET /api/service-directory/departments/ - List departments with service counts.
        """
        departments = ServiceDepartment.objects.annotate(
            service_count=Count('service', filter=Q(service__status=True))
        ).filter(is_active=True, service_count__gt=0).order_by('name')
        serializer = ServiceDepartmentWithCountSerializer(departments, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='search')
    def search(self, request):
        """
        GET /api/service-directory/search/?q= - Search services.
        """
        query = request.query_params.get('q', '').strip()
        if not query:
            return Response(
                {'detail': 'Please provide a search query using ?q='},
                status=status.HTTP_400_BAD_REQUEST
            )
        services = self.get_queryset()
        q_objects = Q(name__icontains=query) | Q(code__icontains=query)
        if hasattr(Service, 'description'):
            q_objects |= Q(description__icontains=query)
        services = services.filter(q_objects).order_by('name')
        serializer = ServiceDirectoryServiceSerializer(services, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='filter')
    def filter_by_department(self, request):
        """
        GET /api/service-directory/filter/?department= - Filter by department.
        """
        dept_id = request.query_params.get('department', '').strip()
        if not dept_id:
            return Response(
                {'detail': 'Please provide department ID using ?department='},
                status=status.HTTP_400_BAD_REQUEST
            )
        try:
            dept_id = int(dept_id)
        except ValueError:
            return Response(
                {'detail': 'Invalid department ID.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        services = self.get_queryset().filter(service_department_id=dept_id).order_by('name')
        serializer = ServiceDirectoryServiceSerializer(services, many=True)
        return Response(serializer.data)