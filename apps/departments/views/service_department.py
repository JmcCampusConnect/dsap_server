from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser, FormParser

from django.db.models import Q
from django.db import transaction
from django.http import HttpResponse

import openpyxl

from apps.departments.models import ServiceDepartment
from apps.departments.serializers import ServiceDepartmentSerializer
from apps.accounts.permissions import (
    CanManageServiceDepartment,
    IsSystemAdmin,
    IsOwnServiceDepartment,
)
from apps.accounts.role_constants import Roles
from apps.audit.models import AuditLog
from common.pagination import StandardPagination


class ServiceDepartmentViewSet(viewsets.ModelViewSet):
    serializer_class = ServiceDepartmentSerializer
    pagination_class = StandardPagination
    ordering_fields = ["code", "name", "is_active", "updated_at"]
    ordering = ["code", "id"]

    def get_queryset(self):
        user = self.request.user

        # Start with base queryset with search/filter capabilities
        qs = ServiceDepartment.objects.all().order_by("code", "id")
        
        # Apply search/filter parameters (only for system admin or full access)
        # For service department roles, we'll filter by their department after applying search
        search = self.request.query_params.get("search", "").strip()
        if search:
            search_filter = (
                Q(code__icontains=search)
                | Q(name__icontains=search)
            )
            normalized_search = search.lower()
            if normalized_search in {"active", "true", "inactive", "false"}:
                search_filter |= Q(
                    is_active=normalized_search in {"active", "true"}
                )
            qs = qs.filter(search_filter)

        code = self.request.query_params.get("code", "").strip()
        if code:
            qs = qs.filter(code=code)

        name = self.request.query_params.get("name", "").strip()
        if name:
            qs = qs.filter(name=name)

        is_active_param = self.request.query_params.get("is_active", "").strip().lower()
        if is_active_param:
            status_values = {
                "true": True,
                "1": True,
                "active": True,
                "false": False,
                "0": False,
                "inactive": False,
            }
            if is_active_param in status_values:
                qs = qs.filter(is_active=status_values[is_active_param])
            else:
                qs = qs.none()

        # Apply role-based filtering
        if user.is_system_admin():
            return qs
        # For service department roles, show only their own department
        if user.has_any_role([Roles.SERVICE_DEPT_ADMIN, Roles.SERVICE_DEPT_STAFF]):
            dept_id = getattr(user.service_department_id, 'id', None)
            if dept_id:
                return qs.filter(id=dept_id)
            return qs.none()
        # Others see nothing (but they won't pass permission anyway)
        return qs.none()
    
    def get_permissions(self):
        # List and retrieve: require authenticated and permission to view own dept(or system admin)
        if self.action in ['list', 'retrieve']:
            return [IsAuthenticated(), IsOwnServiceDepartment()]
        # Create, destroy: only System Admin
        if self.action in ['create', 'destroy']:
            return [IsAuthenticated(), IsSystemAdmin()]
        # Department profiles can only be changed by system or department admins.
        return [IsAuthenticated(), CanManageServiceDepartment()]

    def perform_create(self, serializer):
        instance = serializer.save()
        AuditLog.log(
            request=self.request,
            action="CREATE",
            obj=instance,
            changes=self.get_serializer(instance).data,
        )

    def perform_update(self, serializer):
        instance = self.get_object()
        old_data = self.get_serializer(instance).data
        updated_instance = serializer.save()
        new_data = self.get_serializer(updated_instance).data

        changes = {}
        is_active_changed = False
        old_is_active = old_data.get('is_active')
        new_is_active = new_data.get('is_active')
        
        for key, new_value in new_data.items():
            old_value = old_data.get(key)
            if old_value != new_value:
                changes[key] = {"old": old_value, "new": new_value}
                if key == 'is_active':
                    is_active_changed = True

        # Log as ACTIVATE or DEACTIVATE if only status is changing
        if is_active_changed and len(changes) == 1:
            if old_is_active is True and new_is_active is False:
                action = "DEACTIVATE"
            elif old_is_active is False and new_is_active is True:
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

    def destroy(self, request, *args, **kwargs):
        """Soft delete (deactivate) a service department."""
        department = self.get_object()
        snapshot = self.get_serializer(department).data
        object_id = department.pk

        department.is_active = False
        department.save(update_fields=["is_active", "updated_at"])

        AuditLog.log(
            request=request,
            action="DEACTIVATE",
            obj=department,
            object_id=object_id,
            changes=snapshot,
        )

        return Response(
            {"message": "Service Department deactivated successfully."},
            status=status.HTTP_200_OK
        )

    @action(detail=False, methods=["get"], url_path="options")
    def get_options(self, request):
        """
        Dropdown options for the service department filter UI.
        """
        # Apply permission filtering for options
        user = request.user
        base_qs = ServiceDepartment.objects.all()
        
        if not user.is_system_admin():
            if user.has_any_role([Roles.SERVICE_DEPT_ADMIN, Roles.SERVICE_DEPT_STAFF]):
                dept_id = getattr(user.service_department_id, 'id', None)
                if dept_id:
                    base_qs = base_qs.filter(id=dept_id)
                else:
                    base_qs = base_qs.none()

        codes = list(
            base_qs.exclude(code="").values_list("code", flat=True).distinct().order_by("code")
        )
        names = list(
            base_qs.exclude(name="").values_list("name", flat=True).distinct().order_by("name")
        )

        return Response({
            "codes": [{"value": c, "label": c} for c in codes],
            "names": [{"value": n, "label": n} for n in names],
            "statuses": [
                {"value": "true", "label": "Active"},
                {"value": "false", "label": "Inactive"},
            ],
        })

    @action(detail=False, methods=["get"], url_path="export")
    def export_excel(self, request):
        qs = self.get_queryset()

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Service Departments"

        headers = ["Code", "Name", "Is Active"]
        ws.append(headers)

        for department in qs:
            ws.append([
                department.code,
                department.name,
                str(department.is_active).lower(),
            ])

        response = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = "attachment; filename=service_departments.xlsx"
        wb.save(response)

        AuditLog.log(
            request=request,
            action="EXPORT",
            obj=ServiceDepartment,
            object_id="EXPORT_SERVICE_DEPARTMENTS",
            object_repr="Exported Service Departments",
            changes={"exported_count": qs.count()},
        )

        return response

    @action(detail=False, methods=["post"], url_path="import", parser_classes=[MultiPartParser, FormParser])
    def import_excel(self, request):
        # Only system admin can import
        if not request.user.is_system_admin():
            return Response(
                {"error": "Only system administrators can import departments."},
                status=status.HTTP_403_FORBIDDEN
            )

        file = request.FILES.get("file")
        if not file:
            return Response({"error": "No file uploaded"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            wb = openpyxl.load_workbook(file, data_only=True)
            ws = wb.active
        except Exception:
            return Response({"error": "Invalid Excel file format"}, status=status.HTTP_400_BAD_REQUEST)

        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            return Response({"error": "File is empty or contains only headers"}, status=status.HTTP_400_BAD_REQUEST)

        headers = [str(h).strip() for h in rows[0] if h is not None]
        expected_headers = ["Code", "Name", "Is Active"]

        if len(headers) < len(expected_headers) or headers[:len(expected_headers)] != expected_headers:
            return Response(
                {"error": f"Invalid headers. Expected: {', '.join(expected_headers)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        errors = []
        valid_departments = []
        db_existing_codes = set(ServiceDepartment.objects.values_list("code", flat=True))
        seen_codes_in_file = set()

        for row_idx, row in enumerate(rows[1:], start=2):
            if not any(row):
                continue

            code = str(row[0]).strip().upper() if row[0] is not None else ""
            name = str(row[1]).strip() if row[1] is not None else ""
            is_active_value = (
                str(row[2]).strip().lower()
                if len(row) > 2 and row[2] is not None
                else "true"
            )
            status_values = {
                "true": True,
                "1": True,
                "active": True,
                "false": False,
                "0": False,
                "inactive": False,
            }

            row_errors = []
            if not code:
                row_errors.append("Department Code is required.")
            elif len(code) > 20:
                row_errors.append("Department Code cannot exceed 20 characters.")
            elif code in db_existing_codes:
                row_errors.append(f"Department Code '{code}' already exists.")
            elif code in seen_codes_in_file:
                row_errors.append(f"Duplicate Department Code '{code}' found within the uploaded Excel file.")
            else:
                seen_codes_in_file.add(code)

            if not name:
                row_errors.append("Department Name is required.")
            elif len(name) > 150:
                row_errors.append("Department Name exceeds the maximum allowed length.")

            if is_active_value not in status_values:
                row_errors.append("Is Active must be true or false.")

            if row_errors:
                errors.append({"row": row_idx, "errors": row_errors})
            else:
                valid_departments.append(
                    ServiceDepartment(
                        code=code,
                        name=name,
                        is_active=status_values.get(is_active_value, True),
                    )
                )

        if errors:
            return Response(
                {"error": "Validation failed for some rows", "details": errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            ServiceDepartment.objects.bulk_create(valid_departments)
            AuditLog.log(
                request=request,
                action="IMPORT",
                obj=ServiceDepartment,
                object_id="BULK_IMPORT",
                object_repr="Imported Service Departments",
                changes={"imported_count": len(valid_departments)},
            )

        return Response(
            {"message": f"Successfully imported {len(valid_departments)} departments"},
            status=status.HTTP_201_CREATED,
        )
