import hashlib
import hmac
import secrets
from django.db.models import Q
from django.utils import timezone


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_tab_id(tab_id: str) -> str:
    return sha256_hex(tab_id)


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


def revoke_user_sessions(user, reason, exclude_session_id=None):
    from apps.accounts.models import UserSession
    from apps.audit.models import AuditLog

    now = timezone.now()
    queryset = UserSession.objects.filter(user=user, revoked_at__isnull=True)
    if exclude_session_id is not None:
        queryset = queryset.exclude(session_id=exclude_session_id)
    session_count = queryset.update(revoked_at=now, revoked_reason=reason)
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
