"""Per-tab auth endpoints: login / refresh / me / logout.

Thin views over ``apps.accounts.services``. Credentials travel in request /
response bodies (stored by the frontend in ``sessionStorage``); no cookies,
no per-request tab header. ``tab_id`` is accepted on login only and stored
as a SHA-256 hash on the session row.
"""

from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.services import (
    InvalidRefreshToken,
    RefreshTokenReuseDetected,
    SessionExpired,
    SessionRevoked,
    create_session,
    revoke_session,
    rotate_refresh_token,
)
from apps.audit.models import AuditLog
from ..role_constants import get_accessible_menus, get_capabilities
from ..serializers import LoginSerializer, MeSerializer, RefreshSerializer


def me_payload(user, session_id=None):
    student = getattr(user, "student", None)
    role_name = user.role_name or ""
    department = ""
    department_name = None
    degree = None
    branch = None

    if role_name == "STUDENT":
        academic_department = (
            student.academic_department_id if student else None
        )
        if academic_department:
            department_name = academic_department.code
            degree = academic_department.degree
            branch = academic_department.branch
            department = " - ".join(
                part
                for part in (
                    academic_department.code,
                    academic_department.degree,
                    academic_department.branch,
                )
                if part
            )
    elif role_name in ("SYSTEM_ADMIN", "SERVICE_DEPT_ADMIN", "SERVICE_DEPT_STAFF"):
        if user.service_department_id:
            department = user.service_department_id.name

    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "student_name": student.name if student else None,
        "register_number": student.register_number if student else None,
        "mobile_number": student.mobile_number if student else None,
        "year_of_admission": student.year_of_admission if student else None,
        "dob": student.dob if student else None,
        "section": student.section if student else None,
        "stream": student.stream if student else None,
        "role": role_name,
        "role_id": user.role_id.id if user.role_id else None,
        "service_department_id": getattr(user.service_department_id, "id", None)
        if user.service_department_id
        else None,
        "is_active": user.is_active,
        "department": department,
        "department_name": department_name,
        "degree": degree,
        "branch": branch,
        "menus": get_accessible_menus(role_name),
        "capabilities": get_capabilities(role_name),
        "session_id": str(session_id) if session_id else None,
    }


def _validated_me(user, session_id=None):
    serializer = MeSerializer(data={k: v for k, v in me_payload(user, session_id).items() if k != "id"})
    serializer.is_valid(raise_exception=True)
    return serializer.data


class LoginView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.user
        tab_id = serializer.validated_data.get("tab_id") or ""

        session, access_token, refresh_token = create_session(user, tab_id=tab_id)

        user.last_login = timezone.now()
        user.save(update_fields=["last_login"])

        AuditLog.log(
            request=request,
            action="LOGIN",
            object_repr=f"User logged in ({user.username})",
            changes={"success": True, "session_id": str(session.session_id)},
            obj=user,
            user=user,
        )

        return Response(
            {
                "session_id": str(session.session_id),
                "access_token": access_token,
                "refresh_token": refresh_token,
                "user": me_payload(user, session.session_id),
            },
            status=status.HTTP_200_OK,
        )


class RefreshView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            session, access_token, refresh_token = rotate_refresh_token(
                serializer.validated_data["refresh_token"], request=request
            )
        except RefreshTokenReuseDetected:
            return Response(
                {"detail": "Refresh token reuse detected.", "code": "refresh_reuse_detected"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        except SessionRevoked:
            return Response(
                {"detail": "Session is revoked.", "code": "session_revoked"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        except SessionExpired:
            return Response(
                {"detail": "Session has expired.", "code": "session_expired"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        except InvalidRefreshToken:
            return Response(
                {"detail": "Refresh token is invalid.", "code": "invalid_refresh"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        AuditLog.log(
            request=request,
            action="REFRESH",
            object_repr=f"Session refreshed ({session.user_id.username})",
            changes={"session_id": str(session.session_id)},
            obj=session.user_id,
            user=session.user_id,
        )
        return Response(
            {
                "session_id": str(session.session_id),
                "access_token": access_token,
                "refresh_token": refresh_token,
            },
            status=status.HTTP_200_OK,
        )


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        session_id = getattr(request.auth, "session_id", None)
        return Response(_validated_me(request.user, session_id), status=status.HTTP_200_OK)


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        session = getattr(request.auth, "session", None)
        if session is not None:
            revoke_session(session)
            AuditLog.log(
                request=request,
                action="LOGOUT",
                object_repr=f"User logged out ({request.user.username})",
                changes={"session_id": str(session.session_id)},
                obj=request.user,
                user=request.user,
            )
        return Response({"detail": "Logged out."}, status=status.HTTP_200_OK)
