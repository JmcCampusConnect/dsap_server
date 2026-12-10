import re
import uuid
from datetime import timedelta

import jwt
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions
from rest_framework_simplejwt.authentication import JWTAuthentication

from apps.accounts.models import UserSession
from apps.accounts.services import compare_hash, hash_tab_id


class SessionJWTAuthentication(JWTAuthentication):
    def authenticate_header(self, request):
        return "Bearer"

    def authenticate(self, request):
        header = self.get_header(request)
        if header is None:
            return None

        raw_token = self.get_raw_token(header)
        if raw_token is None:
            return None

        try:
            validated_token = self.get_validated_token(raw_token)
        except Exception as exc:
            try:
                payload = jwt.decode(
                    raw_token,
                    settings.SECRET_KEY,
                    algorithms=["HS256"],
                    options={"verify_exp": False, "verify_signature": True},
                )
                exp = payload.get("exp")
                if exp is not None and exp < timezone.now().timestamp():
                    raise exceptions.AuthenticationFailed(
                        "The access token has expired.",
                        code="token_expired",
                    )
            except exceptions.AuthenticationFailed:
                raise
            except Exception:
                pass
            raise exc

        try:
            session_uuid = uuid.UUID(str(validated_token.get("sid")))
        except (TypeError, ValueError, AttributeError):
            raise exceptions.AuthenticationFailed("Session is missing.", code="session_revoked")

        tab_id = request.headers.get("X-Auth-Tab-ID")
        if not tab_id or not re.fullmatch(r"[0-9a-f]{32}", tab_id):
            raise exceptions.AuthenticationFailed(
                "Authentication tab identifier is required.",
                code="tab_id_required",
            )

        now = timezone.now()
        session = (
            UserSession.objects.select_related("user")
            .filter(session_id=session_uuid)
            .first()
        )
        if session is None:
            raise exceptions.AuthenticationFailed("Session is revoked.", code="session_revoked")

        if session.revoked_at is not None:
            raise exceptions.AuthenticationFailed("Session is revoked.", code="session_revoked")
        if not session.user.is_active:
            raise exceptions.AuthenticationFailed("Session is revoked.", code="session_revoked")
        if now >= session.absolute_expires_at or now >= session.refresh_expires_at:
            raise exceptions.AuthenticationFailed("Session has expired.", code="session_expired")

        if not compare_hash(session.tab_id_hash, hash_tab_id(tab_id)):
            raise exceptions.AuthenticationFailed(
                "Authentication tab mismatch.",
                code="tab_mismatch",
            )

        idle_timeout = settings.SESSION_IDLE_TIMEOUT.get(
            session.user.role_name,
            timedelta(minutes=30),
        )
        if now - session.last_activity_at > idle_timeout:
            session.revoked_at = now
            session.revoked_reason = "idle_timeout"
            session.save(update_fields=["revoked_at", "revoked_reason"])
            raise exceptions.AuthenticationFailed(
                "Session has expired.",
                code="session_expired",
            )

        view_name = getattr(getattr(request, "resolver_match", None), "view_name", "")
        if view_name in {"auth-me", "auth-logout-all", "auth:me", "auth:logout-all"}:
            return (session.user, validated_token)

        interval = timedelta(seconds=settings.SESSION_ACTIVITY_UPDATE_INTERVAL_SECONDS)
        with transaction.atomic():
            UserSession.objects.filter(
                pk=session.pk,
                last_activity_at__lt=now - interval,
            ).update(last_activity_at=now)

        return (session.user, validated_token)
