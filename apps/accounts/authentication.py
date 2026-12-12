"""DRF authentication for per-tab sessions.

Validates the Bearer access token (signature + expiry), requires its
``session_id`` claim to reference a live ``UserSession`` row, and rejects
revoked/expired sessions or inactive users. The returned ``request.auth``
is a :class:`SessionAuth` exposing ``session_id``, ``session`` and
``payload``.
"""

import uuid

import jwt
from django.conf import settings
from django.utils import timezone
from rest_framework import exceptions
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken as JWTInvalidToken

from apps.accounts.models import UserSession


class SessionAuth:
    def __init__(self, payload, session):
        self.payload = payload
        self.session = session
        self.session_id = str(session.session_id)


class PerTabSessionAuthentication(JWTAuthentication):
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
        except JWTInvalidToken as exc:
            # Distinguish an expired (but well-signed) token so clients can
            # refresh instead of treating it as a hard failure.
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
            raise exceptions.AuthenticationFailed(str(exc), code="invalid_token")

        try:
            session_uuid = uuid.UUID(str(validated_token.get("session_id")))
        except (TypeError, ValueError, AttributeError):
            raise exceptions.AuthenticationFailed(
                "Session is missing.", code="session_revoked"
            )

        session = (
            UserSession.objects.select_related("user_id")
            .filter(session_id=session_uuid)
            .first()
        )
        if session is None or session.revoked_at is not None:
            raise exceptions.AuthenticationFailed(
                "Session is revoked.", code="session_revoked"
            )

        user = session.user_id
        if not user.is_active:
            raise exceptions.AuthenticationFailed(
                "Session is revoked.", code="session_revoked"
            )

        now = timezone.now()
        if now >= session.absolute_expires_at or now >= session.refresh_expires_at:
            raise exceptions.AuthenticationFailed(
                "Session has expired.", code="session_expired"
            )

        return (user, SessionAuth(dict(validated_token.payload), session))
