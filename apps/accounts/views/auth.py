import time
import re
from datetime import timedelta
from django.conf import settings
from django.utils import timezone
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.exceptions import AuthenticationFailed, ValidationError, PermissionDenied
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.tokens import RefreshToken, AccessToken
from rest_framework_simplejwt.views import TokenObtainPairView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken, BlacklistedToken

from apps.accounts.tokens import (
    CustomRefreshToken,
    build_impersonation_access_token,
    build_impersonation_refresh_token,
)
from apps.audit.models import AuditLog
from ..serializers import CustomTokenObtainPairSerializer, ValidateTokenSerializer, ImpersonateStartSerializer
from ..role_constants import Roles, get_accessible_menus, get_capabilities
from ..permissions import IsSystemAdmin, IsNotImpersonating
from ..models import User, ImpersonationSession


if settings.DEBUG:
    REFRESH_COOKIE_NAME = "refresh"
    TAB_REFRESH_COOKIE_PREFIX = "refresh"
    REFRESH_COOKIE_PATH = "/"
    TAB_REFRESH_COOKIE_PATH = "/"
    COOKIE_SECURE = False
else:
    REFRESH_COOKIE_NAME = "__Host-refresh"
    TAB_REFRESH_COOKIE_PREFIX = "__Secure-refresh"
    REFRESH_COOKIE_PATH = "/api/auth/refresh/"
    TAB_REFRESH_COOKIE_PATH = "/api/auth/"
    COOKIE_SECURE = True

if settings.DEBUG:
    IMPERSONATION_REFRESH_COOKIE_NAME = "impersonation_refresh"
    IMPERSONATION_REFRESH_TAB_COOKIE_PREFIX = "impersonation_refresh"
else:
    IMPERSONATION_REFRESH_COOKIE_NAME = "__Secure-impersonation-refresh"
    IMPERSONATION_REFRESH_TAB_COOKIE_PREFIX = "__Secure-impersonation-refresh"

IMPERSONATION_REFRESH_COOKIE_PATH = "/api/auth/impersonate/"


def _get_refresh_cookie_name(request) -> str:
    tab_id = request.headers.get("X-Auth-Tab-ID")
    if tab_id is None:
        return REFRESH_COOKIE_NAME
    if not re.fullmatch(r"[0-9a-f]{32}", tab_id):
        raise ValidationError("Invalid authentication tab identifier.")
    return f"{TAB_REFRESH_COOKIE_PREFIX}-{tab_id}"


def _get_refresh_cookie_path(cookie_name: str) -> str:
    if cookie_name.startswith(f"{TAB_REFRESH_COOKIE_PREFIX}-"):
        return TAB_REFRESH_COOKIE_PATH
    return REFRESH_COOKIE_PATH


def _get_impersonation_refresh_cookie_name(request) -> str:
    tab_id = request.headers.get("X-Auth-Tab-ID")
    if tab_id is None:
        return IMPERSONATION_REFRESH_COOKIE_NAME
    if not re.fullmatch(r"[0-9a-f]{32}", tab_id):
        raise ValidationError("Invalid authentication tab identifier.")
    return f"{IMPERSONATION_REFRESH_TAB_COOKIE_PREFIX}-{tab_id}"


def _set_refresh_cookie(
    response,
    refresh_token: str,
    max_age: int = None,
    cookie_name: str = REFRESH_COOKIE_NAME,
    cookie_path: str = REFRESH_COOKIE_PATH,
) -> None:
    response.set_cookie(
        cookie_name,
        refresh_token,
        max_age=max_age,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="Strict",
        path=cookie_path,
    )


def _impersonation_refresh_error(cookie_name: str, detail: str, code: str):
    response = Response(
        {"detail": detail, "code": code},
        status=status.HTTP_401_UNAUTHORIZED,
    )
    response.delete_cookie(cookie_name, path=IMPERSONATION_REFRESH_COOKIE_PATH)
    return response


def build_session_payload(user: User, access_payload: dict) -> dict:
    if not user.is_active:
        raise ValidationError("User account is inactive")

    student = getattr(user, 'student', None)
    role_name = user.role_name or ""
    department = ""
    department_name = None
    degree = None
    branch = None

    if role_name == "STUDENT":
        academic_department = getattr(student, 'academic_department', None)
        if academic_department:
            department_name = academic_department.code
            degree = academic_department.degree
            branch = academic_department.branch
            department = ' - '.join(
                part for part in (
                    academic_department.code,
                    academic_department.degree,
                    academic_department.branch,
                ) if part
            )
    elif role_name in ("SYSTEM_ADMIN", "SERVICE_DEPT_ADMIN", "SERVICE_DEPT_STAFF"):
        if user.service_department_id:
            department = user.service_department_id.name

    impersonation_info = None
    if access_payload.get('is_impersonation'):
        impersonation_info = {
            'active': True,
            'session_id': access_payload.get('impersonation_session_id'),
            'impersonator': {
                'id': access_payload.get('impersonator_id'),
                'username': access_payload.get('impersonator_name'),
            },
            'expires_at': access_payload.get('exp'),
        }

    data = {
        'valid': True,
        'username': user.username,
        'email': user.email,
        'student_name': student.name if student else None,
        'register_number': student.register_number if student else None,
        'mobile_number': student.mobile_number if student else None,
        'year_of_admission': student.year_of_admission if student else None,
        'dob': student.dob if student else None,
        'section': student.section if student else None,
        'stream': student.stream if student else None,
        'role': role_name,
        'role_id': user.role_id.id if user.role_id else None,
        'service_department_id': getattr(user.service_department_id, 'id', None) if user.service_department_id else None,
        'is_active': user.is_active,
        'department': department,
        'department_name': department_name,
        'degree': degree,
        'branch': branch,
        'menus': get_accessible_menus(role_name),
        'capabilities': get_capabilities(role_name),
        'session_started_at': access_payload.get('session_started_at'),
        'impersonation': impersonation_info,
    }
    serializer = ValidateTokenSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


class LoginView(TokenObtainPairView):

    serializer_class = CustomTokenObtainPairSerializer
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request, *args, **kwargs):
        user = None
        try:
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            user = serializer.user

            refresh_token_str = serializer.validated_data.get('refresh')

            access_token = AccessToken.for_user(user)
            session_started_at = int(time.time())
            access_token['session_started_at'] = session_started_at
            access_token['role'] = user.role_name or ""

            response = Response({
                'access': str(access_token),
            }, status=status.HTTP_200_OK)

            cookie_name = _get_refresh_cookie_name(request)
            _set_refresh_cookie(
                response,
                refresh_token_str,
                max_age=None,
                cookie_name=cookie_name,
                cookie_path=_get_refresh_cookie_path(cookie_name),
            )

            AuditLog.log(
                request=request,
                action='LOGIN',
                object_repr=f"User logged in" + (f" ({user.username})"),
                changes={'success': True},
                obj=user,
                user=user
            )

            user.last_login = timezone.now()
            user.save(update_fields=['last_login'])

            return response

        except AuthenticationFailed as e:
            raise

        except Exception as e:
            raise


class ValidateTokenView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        access_payload = request.auth.payload
        data = build_session_payload(user, access_payload)
        return Response(data, status=status.HTTP_200_OK)


class CookieTokenRefreshView(APIView):

    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        cookie_name = _get_refresh_cookie_name(request)
        refresh_token = request.COOKIES.get(cookie_name)
        if not refresh_token:
            return Response(
                {"detail": "Refresh token is missing.", "code": "refresh_token_missing"},
                status=status.HTTP_401_UNAUTHORIZED
            )

        try:
            old_token = RefreshToken(refresh_token)
        except TokenError as e:
            response = Response({"detail": str(e)}, status=status.HTTP_401_UNAUTHORIZED)
            response.delete_cookie(cookie_name, path=_get_refresh_cookie_path(cookie_name))
            return response

        try:
            user = User.objects.get(id=old_token['user_id'])
        except User.DoesNotExist:
            response = Response({"detail": "User not found."}, status=status.HTTP_401_UNAUTHORIZED)
            response.delete_cookie(cookie_name, path=_get_refresh_cookie_path(cookie_name))
            return response

        if not user.is_active:
            response = Response({"detail": "User account is inactive."}, status=status.HTTP_403_FORBIDDEN)
            response.delete_cookie(cookie_name, path=_get_refresh_cookie_path(cookie_name))
            return response

        session_started_at = old_token.payload.get('session_started_at')

        try:
            new_refresh = CustomRefreshToken.for_user(user, session_started_at=session_started_at)
        except Exception:
            response = Response(
                {"detail": "Refresh token reuse detected.", "code": "token_reuse_detected"},
                status=status.HTTP_401_UNAUTHORIZED
            )
            response.delete_cookie(cookie_name, path=_get_refresh_cookie_path(cookie_name))
            return response

        try:
            old_token.blacklist()
        except TokenError:
            response = Response(
                {"detail": "Refresh token reuse detected.", "code": "token_reuse_detected"},
                status=status.HTTP_401_UNAUTHORIZED
            )
            response.delete_cookie(cookie_name, path=_get_refresh_cookie_path(cookie_name))
            return response

        new_access = AccessToken.for_user(user)
        new_access['session_started_at'] = session_started_at
        new_access['role'] = user.role_name or ""

        response = Response({"accessToken": str(new_access)}, status=status.HTTP_200_OK)
        _set_refresh_cookie(
            response,
            str(new_refresh),
            max_age=None,
            cookie_name=cookie_name,
            cookie_path=_get_refresh_cookie_path(cookie_name),
        )
        return response


class LogoutView(APIView):

    permission_classes = []

    def post(self, request):
        # Detect an impersonation access token without requiring authentication,
        # so normal cookie-based logout (even with an expired access token) is unchanged.
        # An impersonation token must never blacklist the admin's refresh cookie.
        try:
            _auth_result = JWTAuthentication().authenticate(request)
        except AuthenticationFailed:
            _auth_result = None
        if _auth_result is not None:
            _auth_user, auth_token = _auth_result
            if getattr(auth_token, 'payload', {}).get('is_impersonation'):
                return Response(
                    {
                        'detail': 'This action is not allowed during impersonation.',
                        'code': 'blocked_during_impersonation',
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )

        cookie_name = _get_refresh_cookie_name(request)
        refresh_token = request.COOKIES.get(cookie_name)
        user = None

        if refresh_token:
            try:
                token = RefreshToken(refresh_token)
                user_id = token.payload.get('user_id')
                if user_id:
                    user = User.objects.filter(id=user_id).first()
                token.blacklist()
            except Exception:
                pass

        if user:
            AuditLog.log(
                request=request,
                action='LOGOUT',
                object_repr=f"User logged out ({user.username})",
                changes={'user_id': user.id},
                obj=user,
                user=user,
            )

        response = Response({"detail": "Logged out."}, status=status.HTTP_200_OK)
        response.delete_cookie(cookie_name, path=_get_refresh_cookie_path(cookie_name))
        return response


class LogoutAllView(APIView):

    permission_classes = [IsAuthenticated, IsNotImpersonating]

    def post(self, request):
        user = request.user

        tokens = OutstandingToken.objects.filter(user=user, blacklistedtoken__isnull=True)
        count = tokens.count()

        for token in tokens:
            BlacklistedToken.objects.get_or_create(token=token)

        AuditLog.log(
            request=request,
            action='LOGOUT',
            object_repr=f"User logged out from all sessions ({user.username})",
            changes={'user_id': user.id, 'sessions_logged_out': count},
            obj=user,
            user=user,
        )

        response = Response(
            {'detail': f'All {count} sessions logged out successfully'},
            status=status.HTTP_200_OK
        )
        cookie_name = _get_refresh_cookie_name(request)
        response.delete_cookie(cookie_name, path=_get_refresh_cookie_path(cookie_name))
        return response


def end_impersonation_session(session, reason, request=None):
    """Close an impersonation session exactly once and audit the end. Idempotent.

    ``reason`` is one of ``exit``, ``superseded`` or ``expired``. The end reason
    and duration are stored in the existing AuditLog ``changes`` dict so no new
    model fields are required.
    """
    if not session.is_active:
        return session
    now = timezone.now()
    session.is_active = False
    session.ended_at = now
    session.save(update_fields=['is_active', 'ended_at'])
    duration_seconds = int((now - session.started_at).total_seconds())
    admin_user = getattr(session, 'admin_user', None)
    AuditLog.log(
        request=None,
        user=admin_user,
        action='IMPERSONATE_END',
        obj=session,
        object_repr=f"Impersonation ended for {session.target_user.username}",
        changes={
            'session_id': session.id,
            'target_user_id': session.target_user_id,
            'admin_user_id': session.admin_user_id,
            'ended_reason': reason,
            'duration_seconds': duration_seconds,
        },
        impersonator_id=str(admin_user.id),
        impersonator_name=admin_user.username,
    )
    return session


class ImpersonateView(APIView):
    """
    Initiate an impersonation session.

    Only authenticated active SYSTEM_ADMIN users can start an impersonation session.
    Cannot chain impersonations (IsNotImpersonating).
    Target user must be active and have a role in Roles.impersonatable().
    """

    permission_classes = [IsAuthenticated, IsNotImpersonating, IsSystemAdmin]

    def post(self, request):
        serializer = ImpersonateStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        target_user_id = serializer.validated_data['target_user_id']
        reason = serializer.validated_data['reason']

        if target_user_id == request.user.id:
            return Response(
                {'detail': 'You cannot impersonate yourself.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        target_user = (
            User.objects.select_related('role_id', 'service_department_id')
            .filter(id=target_user_id)
            .first()
        )
        if not target_user:
            return Response(
                {'detail': 'Target user not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not target_user.is_active:
            return Response(
                {'detail': 'Cannot impersonate an inactive user.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if target_user.role_name not in Roles.impersonatable():
            return Response(
                {'detail': f"Cannot impersonate user with role '{target_user.role_name}'."},
                status=status.HTTP_403_FORBIDDEN,
            )

        now = timezone.now()
        # Close any existing active impersonation session for this admin (D4).
        # A still-valid session is superseded; an already-expired one is recorded
        # as expired so every session end is audited exactly once.
        for old in ImpersonationSession.objects.filter(
            admin_user=request.user, is_active=True
        ):
            end_reason = 'expired' if old.expires_at <= now else 'superseded'
            end_impersonation_session(old, end_reason, request=request)

        lifetime_minutes = getattr(settings, 'IMPERSONATION_SESSION_MAX_MINUTES', 30)
        expires_at = now + timedelta(minutes=lifetime_minutes)

        session = ImpersonationSession.objects.create(
            admin_user=request.user,
            target_user=target_user,
            reason=reason,
            expires_at=expires_at,
        )

        token = build_impersonation_access_token(
            target_user=target_user,
            admin_user=request.user,
            session=session,
            lifetime_minutes=lifetime_minutes,
        )

        AuditLog.log(
            request=request,
            action='IMPERSONATE_START',
            obj=session,
            object_repr=f"Impersonation started for {target_user.username}",
            changes={
                'target_user_id': target_user.id,
                'target_username': target_user.username,
                'reason': reason,
                'session_id': session.id,
            },
            impersonator_id=str(request.user.id),
            impersonator_name=request.user.username,
        )

        payload = build_session_payload(target_user, token.payload)
        payload.update({
            'access': str(token),
            'expires_at': int(token['exp']),
            'session_id': session.id,
            'target': {
                'id': target_user.id,
                'username': target_user.username,
                'role_name': target_user.role_name,
            },
        })
        refresh_token = build_impersonation_refresh_token(
            target_user=target_user,
            admin_user=request.user,
            session=session,
        )
        response = Response(payload, status=status.HTTP_200_OK)
        _set_refresh_cookie(
            response,
            str(refresh_token),
            max_age=max(1, int((session.expires_at - timezone.now()).total_seconds())),
            cookie_name=_get_impersonation_refresh_cookie_name(request),
            cookie_path=IMPERSONATION_REFRESH_COOKIE_PATH,
        )
        return response


class ImpersonationRefreshView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        cookie_name = _get_impersonation_refresh_cookie_name(request)
        refresh_token_string = request.COOKIES.get(cookie_name)
        if not refresh_token_string:
            return _impersonation_refresh_error(
                cookie_name,
                "Impersonation refresh token is missing.",
                "impersonation_refresh_missing",
            )

        try:
            refresh_token = RefreshToken(refresh_token_string)
            claims = refresh_token.payload
            session_id = int(claims.get('impersonation_session_id'))
            admin_id = int(claims.get('impersonator_id'))
            target_id = int(claims.get('user_id'))
        except (TokenError, TypeError, ValueError):
            return _impersonation_refresh_error(
                cookie_name,
                "Impersonation session is no longer valid.",
                "impersonation_ended",
            )

        if not claims.get('is_impersonation'):
            return _impersonation_refresh_error(
                cookie_name,
                "Impersonation session is no longer valid.",
                "impersonation_ended",
            )

        expected_session_id = request.data.get('session_id')
        expected_target_id = request.data.get('target_user_id')
        if (
            (expected_session_id is not None and str(expected_session_id) != str(session_id))
            or (expected_target_id is not None and str(expected_target_id) != str(target_id))
        ):
            return _impersonation_refresh_error(
                cookie_name,
                "Impersonation session is no longer valid.",
                "impersonation_ended",
            )

        session = (
            ImpersonationSession.objects.select_related('admin_user', 'target_user')
            .filter(
                id=session_id,
                admin_user_id=admin_id,
                target_user_id=target_id,
            )
            .first()
        )
        if session is None:
            return _impersonation_refresh_error(
                cookie_name,
                "Impersonation session is no longer valid.",
                "impersonation_ended",
            )

        now = timezone.now()
        if session.is_active and session.expires_at <= now:
            end_impersonation_session(session, 'expired', request=request)
            return _impersonation_refresh_error(
                cookie_name,
                "Impersonation session is no longer valid.",
                "impersonation_ended",
            )

        admin_user = session.admin_user
        target_user = session.target_user
        if (
            not session.is_active
            or session.ended_at is not None
            or not admin_user.is_active
            or not admin_user.is_system_admin()
            or not target_user.is_active
            or target_user.role_name not in Roles.impersonatable()
        ):
            return _impersonation_refresh_error(
                cookie_name,
                "Impersonation session is no longer valid.",
                "impersonation_ended",
            )

        remaining = session.expires_at - now
        access_token = build_impersonation_access_token(
            target_user=target_user,
            admin_user=admin_user,
            session=session,
            lifetime_minutes=getattr(settings, 'IMPERSONATION_SESSION_MAX_MINUTES', 30),
        )
        access_token.set_exp(lifetime=remaining)
        access_token['session_started_at'] = claims.get(
            'session_started_at',
            int(session.started_at.timestamp()),
        )

        payload = build_session_payload(target_user, access_token.payload)
        payload.update({
            'access': str(access_token),
            'expires_at': int(access_token['exp']),
            'session_id': session.pk,
            'target': {
                'id': target_user.pk,
                'username': target_user.username,
                'role_name': target_user.role_name,
            },
        })
        return Response(payload, status=status.HTTP_200_OK)


class ImpersonateExitView(APIView):
    """
    End an active impersonation session.

    Can be called by any authenticated user holding an impersonation token.
    Closes the session in DB and records an IMPERSONATE_END audit log.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        cookie_name = _get_impersonation_refresh_cookie_name(request)
        token = getattr(request, 'auth', None)
        payload = getattr(token, 'payload', {})
        if not payload.get('is_impersonation'):
            response = Response(
                {'detail': 'Not currently impersonating.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
            response.delete_cookie(cookie_name, path=IMPERSONATION_REFRESH_COOKIE_PATH)
            return response

        session_id = payload.get('impersonation_session_id')
        admin_id = payload.get('impersonator_id')
        session = (
            ImpersonationSession.objects.select_related('target_user', 'admin_user')
            .filter(
                id=session_id,
                is_active=True,
                admin_user_id=admin_id,
                target_user_id=request.user.id,
            )
            .first()
        )
        if session is None:
            response = Response(
                {'detail': 'No active impersonation session for this token.'},
                status=status.HTTP_404_NOT_FOUND,
            )
            response.delete_cookie(cookie_name, path=IMPERSONATION_REFRESH_COOKIE_PATH)
            return response

        end_impersonation_session(session, 'exit', request=request)

        response = Response({'detail': 'Impersonation ended.'}, status=status.HTTP_200_OK)
        response.delete_cookie(cookie_name, path=IMPERSONATION_REFRESH_COOKIE_PATH)
        return response
