import re
import uuid
from datetime import timedelta

import jwt
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.views import TokenObtainPairView
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import User, UserSession
from apps.accounts.services import (
    compare_hash,
    generate_refresh_token,
    hash_refresh_token,
    hash_tab_id,
    parse_refresh_token,
)
from apps.audit.models import AuditLog
from ..serializers import CustomTokenObtainPairSerializer, MeSerializer
from ..role_constants import get_accessible_menus, get_capabilities


def get_tab_id(request):
    tab_id = request.headers.get("X-Auth-Tab-ID")
    if not tab_id or not re.fullmatch(r"[0-9a-f]{32}", tab_id):
        return None
    return tab_id


def tab_error_response(request):
    from rest_framework.exceptions import ValidationError

    raise ValidationError(
        {"detail": "Authentication tab identifier is required.", "code": "tab_id_required"}
    )


def cookie_name(tab_id):
    if settings.DEBUG:
        return f"refresh-{tab_id}"
    return f"__Secure-refresh-{tab_id}"


def cookie_path():
    return "/api/auth/"


def set_refresh_cookie(response, refresh_token, tab_id):
    response.set_cookie(
        cookie_name(tab_id),
        refresh_token,
        max_age=None,
        httponly=True,
        secure=not settings.DEBUG,
        samesite="Strict",
        path=cookie_path(),
    )


def delete_refresh_cookie(response, tab_id):
    response.delete_cookie(cookie_name(tab_id), path=cookie_path())


def get_ip_address(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def issue_access_token(user, session_id):
    token = AccessToken.for_user(user)
    token["sid"] = str(session_id)
    token["role"] = user.role_name or ""
    return str(token)


def session_expired(session, now):
    if session.revoked_at is not None:
        return True
    if now >= session.absolute_expires_at or now >= session.refresh_expires_at:
        return True
    idle_timeout = settings.SESSION_IDLE_TIMEOUT.get(
        session.user.role_name,
        timedelta(minutes=30),
    )
    if now - session.last_activity_at > idle_timeout:
        return True
    return False


class LoginView(TokenObtainPairView):
    serializer_class = CustomTokenObtainPairSerializer
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request, *args, **kwargs):
        tab_id = get_tab_id(request)
        if tab_id is None:
            tab_error_response(request)

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.user

        now = timezone.now()
        absolute_expires_at = now + settings.SESSION_ABSOLUTE_LIFETIME
        refresh_expires_at = min(
            now + settings.SESSION_REFRESH_SLIDING_LIFETIME,
            absolute_expires_at,
        )

        with transaction.atomic():
            session = UserSession.objects.create(
                user=user,
                tab_id_hash=hash_tab_id(tab_id),
                refresh_token_hash="",
                refresh_expires_at=refresh_expires_at,
                absolute_expires_at=absolute_expires_at,
                last_activity_at=now,
                ip_address=get_ip_address(request),
                user_agent=request.META.get("HTTP_USER_AGENT", "")[:255],
            )
            refresh_token = generate_refresh_token(session.session_id)
            session.refresh_token_hash = hash_refresh_token(refresh_token)
            session.save(update_fields=["refresh_token_hash"])

        access_token = issue_access_token(user, session.session_id)
        user.last_login = now
        user.save(update_fields=["last_login"])

        AuditLog.log(
            request=request,
            action="LOGIN",
            object_repr=f"User logged in ({user.username})",
            changes={"success": True, "session_id": str(session.session_id)},
            obj=user,
            user=user,
        )

        response = Response({"access": access_token}, status=status.HTTP_200_OK)
        set_refresh_cookie(response, refresh_token, tab_id)
        return response


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        student = getattr(user, "student", None)
        role_name = user.role_name or ""
        department = ""
        department_name = None
        degree = None
        branch = None

        if role_name == "STUDENT":
            if student:
                academic_department = student.academic_department_id
            if academic_department:
                department_name = academic_department.code
                degree = academic_department.degree
                branch = academic_department.branch
                department = " - ".join(
                    part for part in (
                        academic_department.code,
                        academic_department.degree,
                        academic_department.branch,
                    ) if part
                )
        elif role_name in ("SYSTEM_ADMIN", "SERVICE_DEPT_ADMIN", "SERVICE_DEPT_STAFF"):
            if user.service_department_id:
                department = user.service_department_id.name

        data = {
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
            "service_department_id": getattr(user.service_department_id, "id", None) if user.service_department_id else None,
            "is_active": user.is_active,
            "department": department,
            "department_name": department_name,
            "degree": degree,
            "branch": branch,
            "menus": get_accessible_menus(role_name),
            "capabilities": get_capabilities(role_name),
            "session_started_at": request.auth.payload.get("session_started_at"),
        }
        serializer = MeSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class CookieTokenRefreshView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        tab_id = get_tab_id(request)
        if tab_id is None:
            tab_error_response(request)

        refresh_token = request.COOKIES.get(cookie_name(tab_id))
        if not refresh_token:
            return Response(
                {"detail": "Refresh token is missing.", "code": "invalid_refresh"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        session_id_text = parse_refresh_token(refresh_token)
        if session_id_text is None:
            return Response(
                {"detail": "Refresh token is invalid.", "code": "invalid_refresh"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        try:
            session_uuid = uuid.UUID(session_id_text)
        except (TypeError, ValueError, AttributeError):
            return Response(
                {"detail": "Refresh token is invalid.", "code": "invalid_refresh"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        now = timezone.now()
        with transaction.atomic():
            session = (
                UserSession.objects.select_for_update()
                .select_related("user")
                .filter(session_id=session_uuid)
                .first()
            )
            if session is None:
                return Response(
                    {"detail": "Refresh token is invalid.", "code": "invalid_refresh"},
                    status=status.HTTP_401_UNAUTHORIZED,
                )

            if not compare_hash(session.tab_id_hash, hash_tab_id(tab_id)):
                return Response(
                    {"detail": "Authentication tab mismatch.", "code": "tab_mismatch"},
                    status=status.HTTP_401_UNAUTHORIZED,
                )

            if session.revoked_at is not None:
                return Response(
                    {"detail": "Session is revoked.", "code": "session_revoked"},
                    status=status.HTTP_401_UNAUTHORIZED,
                )
            if not session.user.is_active:
                return Response(
                    {"detail": "Session is revoked.", "code": "session_revoked"},
                    status=status.HTTP_401_UNAUTHORIZED,
                )
            if now >= session.absolute_expires_at or now >= session.refresh_expires_at:
                return Response(
                    {"detail": "Session has expired.", "code": "session_expired"},
                    status=status.HTTP_401_UNAUTHORIZED,
                )

            idle_timeout = settings.SESSION_IDLE_TIMEOUT.get(
                session.user.role_name,
                timedelta(minutes=30),
            )
            if now - session.last_activity_at > idle_timeout:
                session.revoked_at = now
                session.revoked_reason = "idle_timeout"
                session.save(update_fields=["revoked_at", "revoked_reason"])
                return Response(
                    {"detail": "Session has expired.", "code": "session_expired"},
                    status=status.HTTP_401_UNAUTHORIZED,
                )

            token_hash = hash_refresh_token(refresh_token)
            is_current = compare_hash(session.refresh_token_hash, token_hash)
            is_previous = bool(session.previous_refresh_token_hash) and compare_hash(
                session.previous_refresh_token_hash,
                token_hash,
            )

            if not is_current and not is_previous:
                session.revoked_at = now
                session.revoked_reason = "reuse_detected"
                session.save(update_fields=["revoked_at", "revoked_reason"])
                AuditLog.log(
                    request=request,
                    action="REFRESH_REUSE_DETECTED",
                    object_repr=f"Refresh token reuse detected ({session.user.username})",
                    changes={"session_id": str(session.session_id), "reason": "reuse_detected"},
                    obj=session.user,
                    user=session.user,
                )
                return Response(
                    {"detail": "Refresh token reuse detected.", "code": "session_revoked"},
                    status=status.HTTP_401_UNAUTHORIZED,
                )

            if is_previous:
                if session.rotated_at is None or (now - session.rotated_at).total_seconds() > settings.SESSION_REFRESH_REUSE_GRACE_SECONDS:
                    session.revoked_at = now
                    session.revoked_reason = "reuse_detected"
                    session.save(update_fields=["revoked_at", "revoked_reason"])
                    AuditLog.log(
                        request=request,
                        action="REFRESH_REUSE_DETECTED",
                        object_repr=f"Refresh token reuse detected ({session.user.username})",
                        changes={"session_id": str(session.session_id), "reason": "reuse_detected"},
                        obj=session.user,
                        user=session.user,
                    )
                    return Response(
                        {"detail": "Refresh token reuse detected.", "code": "session_revoked"},
                        status=status.HTTP_401_UNAUTHORIZED,
                    )

            old_hash = session.refresh_token_hash
            new_refresh_token = generate_refresh_token(session.session_id)
            sliding_expiry = min(
                now + settings.SESSION_REFRESH_SLIDING_LIFETIME,
                session.absolute_expires_at,
            )
            session.previous_refresh_token_hash = old_hash
            session.refresh_token_hash = hash_refresh_token(new_refresh_token)
            session.rotated_at = now
            session.refresh_expires_at = sliding_expiry
            session.save(update_fields=[
                "previous_refresh_token_hash",
                "refresh_token_hash",
                "rotated_at",
                "refresh_expires_at",
            ])
            access_token = issue_access_token(session.user, session.session_id)

        AuditLog.log(
            request=request,
            action="REFRESH",
            object_repr=f"Session refreshed ({session.user.username})",
            changes={"session_id": str(session.session_id)},
            obj=session.user,
            user=session.user,
        )
        response = Response({"access": access_token, "accessToken": access_token})
        set_refresh_cookie(response, new_refresh_token, tab_id)
        return response


class LogoutView(APIView):
    permission_classes = []

    def post(self, request):
        tab_id = get_tab_id(request)
        if tab_id is None:
            tab_error_response(request)

        session = None
        refresh_token = request.COOKIES.get(cookie_name(tab_id))
        if refresh_token:
            session_id_text = parse_refresh_token(refresh_token)
            if session_id_text:
                try:
                    session_uuid = uuid.UUID(session_id_text)
                    session = UserSession.objects.filter(session_id=session_uuid).first()
                except (TypeError, ValueError, AttributeError):
                    session = None

        if session is None:
            authorization = request.META.get("HTTP_AUTHORIZATION", "")
            if authorization.startswith("Bearer "):
                raw_token = authorization.split(" ", 1)[1]
                try:
                    payload = jwt.decode(
                        raw_token,
                        settings.SECRET_KEY,
                        algorithms=["HS256"],
                        options={"verify_exp": False},
                    )
                    session_id = payload.get("sid")
                    session = UserSession.objects.filter(session_id=session_id).first()
                except (jwt.InvalidTokenError, TypeError, ValueError):
                    session = None

        if session is not None:
            now = timezone.now()
            if session.revoked_at is None:
                session.revoked_at = now
                session.revoked_reason = "logout"
                session.save(update_fields=["revoked_at", "revoked_reason"])
                AuditLog.log(
                    request=request,
                    action="LOGOUT",
                    object_repr=f"User logged out ({session.user.username})",
                    changes={"session_id": str(session.session_id), "reason": "logout"},
                    obj=session.user,
                    user=session.user,
                )

        response = Response({"detail": "Logged out."}, status=status.HTTP_200_OK)
        delete_refresh_cookie(response, tab_id)
        return response


class LogoutAllView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        tab_id = get_tab_id(request)
        if tab_id is None:
            tab_error_response(request)

        now = timezone.now()
        sessions = UserSession.objects.filter(user=request.user, revoked_at__isnull=True)
        count = sessions.count()
        sessions.update(revoked_at=now, revoked_reason="logout_all")

        AuditLog.log(
            request=request,
            action="LOGOUT_ALL",
            object_repr=f"User logged out from all sessions ({request.user.username})",
            changes={"reason": "logout_all", "sessions_logged_out": count},
            obj=request.user,
            user=request.user,
        )

        response = Response(
            {"detail": f"All {count} sessions logged out successfully"},
            status=status.HTTP_200_OK,
        )
        delete_refresh_cookie(response, tab_id)
        return response
