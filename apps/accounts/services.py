"""Per-tab session services.

Every successful login creates one ``UserSession`` row. Access tokens are
short-lived JWTs carrying a ``session_id`` claim; refresh tokens are opaque
``"{session_id}.{secret}"`` strings of which only the SHA-256 hash is stored.
Rotation is atomic (transaction + row lock) with reuse detection: presenting
the previous refresh token (or any non-current token for a known session)
revokes the session.
"""

import hashlib
import hmac
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import UserSession


class InvalidRefreshToken(Exception):
    code = "invalid_refresh"


class SessionRevoked(Exception):
    code = "session_revoked"


class SessionExpired(Exception):
    code = "session_expired"


class RefreshTokenReuseDetected(Exception):
    code = "refresh_reuse_detected"


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_tab_id(tab_id: str) -> str:
    return sha256_hex(tab_id or "")


def hash_refresh_token(refresh_token: str) -> str:
    return sha256_hex(refresh_token)


def compare_hash(actual: str, expected: str) -> bool:
    return hmac.compare_digest(actual or "", expected or "")


def generate_refresh_token(session_id) -> str:
    return f"{session_id}.{secrets.token_urlsafe(32)}"


def parse_refresh_token(refresh_token: str):
    if not refresh_token or "." not in refresh_token:
        return None
    session_id, secret = refresh_token.split(".", 1)
    if not session_id or not secret:
        return None
    return session_id


def issue_access_token(user, session_id) -> str:
    token = AccessToken.for_user(user)
    token["session_id"] = str(session_id)
    token["role"] = user.role_name or ""
    return str(token)


def _refresh_lifetime() -> timedelta:
    return timedelta(days=settings.PER_TAB_REFRESH_TOKEN_DAYS)


def _absolute_lifetime() -> timedelta:
    return timedelta(days=settings.PER_TAB_ABSOLUTE_SESSION_DAYS)


def create_session(user, tab_id=None):
    """Create a new session row and return (session, access, refresh)."""
    now = timezone.now()
    session_id = uuid.uuid4()
    refresh_token = generate_refresh_token(session_id)
    absolute_expires_at = now + _absolute_lifetime()
    refresh_expires_at = min(now + _refresh_lifetime(), absolute_expires_at)
    with transaction.atomic():
        session = UserSession.objects.create(
            session_id=session_id,
            user_id=user,
            tab_id_hash=hash_tab_id(tab_id or ""),
            refresh_token_hash=hash_refresh_token(refresh_token),
            refresh_expires_at=refresh_expires_at,
            absolute_expires_at=absolute_expires_at,
        )
    access_token = issue_access_token(user, session.session_id)
    return session, access_token, refresh_token


def _audit_reuse(request, session):
    from apps.audit.models import AuditLog

    AuditLog.log(
        request=request,
        action="REFRESH_REUSE_DETECTED",
        object_repr=f"Refresh token reuse detected ({session.user_id.username})",
        changes={"session_id": str(session.session_id)},
        obj=session.user_id,
        user=session.user_id,
    )


def rotate_refresh_token(refresh_token, request=None):
    """Validate and rotate a refresh token atomically.

    Returns (session, new_access_token, new_refresh_token).
    Raises InvalidRefreshToken / SessionRevoked / SessionExpired /
    RefreshTokenReuseDetected (the latter revokes the session).
    """
    session_id_text = parse_refresh_token(refresh_token or "")
    if session_id_text is None:
        raise InvalidRefreshToken("Refresh token is invalid.")
    try:
        session_uuid = uuid.UUID(session_id_text)
    except (TypeError, ValueError, AttributeError):
        raise InvalidRefreshToken("Refresh token is invalid.")

    now = timezone.now()
    result = None
    failure = None
    # Exceptions are raised only after the atomic block commits: raising
    # inside would roll back the reuse revocation and its audit row.
    with transaction.atomic():
        try:
            session = (
                UserSession.objects.select_for_update()
                .select_related("user_id")
                .get(session_id=session_uuid)
            )
        except UserSession.DoesNotExist:
            failure = InvalidRefreshToken("Refresh token is invalid.")
            session = None

        if session is not None:
            user = session.user_id
            if session.revoked_at is not None or not user.is_active:
                failure = SessionRevoked("Session is revoked.")
            elif now >= session.absolute_expires_at or now >= session.refresh_expires_at:
                failure = SessionExpired("Session has expired.")
            elif compare_hash(session.refresh_token_hash, hash_refresh_token(refresh_token)):
                new_refresh_token = generate_refresh_token(session.session_id)
                session.previous_refresh_token_hash = session.refresh_token_hash
                session.refresh_token_hash = hash_refresh_token(new_refresh_token)
                session.refresh_expires_at = min(
                    now + _refresh_lifetime(), session.absolute_expires_at
                )
                session.save(
                    update_fields=[
                        "previous_refresh_token_hash",
                        "refresh_token_hash",
                        "refresh_expires_at",
                    ]
                )
                access_token = issue_access_token(user, session.session_id)
                result = (session, access_token, new_refresh_token)
            else:
                # Presented token is not the current one: either the previous
                # (rotated-out) token or a forged/older token for this session.
                # Treat as reuse and revoke only this session.
                session.revoked_at = now
                session.save(update_fields=["revoked_at"])
                _audit_reuse(request, session)
                failure = RefreshTokenReuseDetected("Refresh token reuse detected.")

    if failure is not None:
        raise failure
    return result


def revoke_session(session) -> bool:
    """Revoke exactly one session. Returns True if it was newly revoked."""
    if session.revoked_at is not None:
        return False
    session.revoked_at = timezone.now()
    session.save(update_fields=["revoked_at"])
    return True


def revoke_user_sessions(user, reason=None, exclude_session_id=None):
    """Revoke all live sessions of a user (password change, deactivation).

    ``reason`` is recorded in the audit log only; the session model has no
    reason field. Used by user/student management flows, not by logout.
    """
    from apps.audit.models import AuditLog

    now = timezone.now()
    queryset = UserSession.objects.filter(user_id=user, revoked_at__isnull=True)
    if exclude_session_id is not None:
        queryset = queryset.exclude(session_id=exclude_session_id)
    session_count = queryset.update(revoked_at=now)
    if session_count:
        AuditLog.log(
            request=None,
            action="SESSION_REVOKED",
            object_repr=f"Sessions revoked ({user.username})",
            changes={"reason": reason, "sessions_revoked": session_count},
            obj=user,
            user=user,
        )
    return session_count
