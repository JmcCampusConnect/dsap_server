"""
Per-tab independent session auth tests.

Covers: login creates a separate session per login (same user included),
two users/tabs simultaneously, /me validation, refresh rotation + reuse
detection (revokes only that session), logout revoking only the current
session, revoked/expired/invalid rejection, hashed storage, audit +
last_login semantics, and the purge management command.
"""

import hashlib
from datetime import timedelta

import jwt
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import Role, User, UserSession
from apps.accounts.services import create_session, hash_refresh_token, hash_tab_id
from apps.audit.models import AuditLog

LOGIN_URL = "/api/auth/login/"
REFRESH_URL = "/api/auth/refresh/"
ME_URL = "/api/auth/me/"
LOGOUT_URL = "/api/auth/logout/"
PASSWORD = "secret123"


def make_user(username, role_name="STUDENT", is_active=True, email=None):
    role, _ = Role.objects.get_or_create(name=role_name)
    return User.objects.create(
        username=username,
        email=email or f"{username}@example.com",
        password_hash=make_password(PASSWORD),
        role_id=role,
        is_active=is_active,
    )


def login(client, username, tab_id="tab-1", password=PASSWORD):
    return client.post(
        LOGIN_URL,
        {"username": username, "password": password, "tab_id": tab_id},
        format="json",
    )


def client_with(access_token):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")
    return client


class PerTabAuthTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()  # login/anon throttles are cache-backed across tests
        self.user_a = make_user("userA")
        self.user_b = make_user("userB", role_name="SERVICE_DEPT_STAFF")
        self.anon = APIClient()

    # -- login ---------------------------------------------------------
    def test_login_returns_spec_shape_and_stores_hashes_only(self):
        tab_id = "3f6b2d8e-1234-4abc-9def-0123456789ab"
        response = login(self.anon, "userA", tab_id=tab_id)
        self.assertEqual(response.status_code, 200, response.data)

        self.assertIn("session_id", response.data)
        self.assertIn("access_token", response.data)
        self.assertIn("refresh_token", response.data)
        self.assertEqual(response.data["user"]["id"], self.user_a.id)
        self.assertEqual(response.data["user"]["username"], "userA")
        self.assertIn("menus", response.data["user"])
        self.assertIn("capabilities", response.data["user"])

        session = UserSession.objects.get(session_id=response.data["session_id"])
        self.assertEqual(session.user_id_id, self.user_a.id)
        self.assertEqual(session.tab_id_hash, hash_tab_id(tab_id))
        self.assertEqual(len(session.tab_id_hash), 64)
        self.assertEqual(
            session.refresh_token_hash,
            hash_refresh_token(response.data["refresh_token"]),
        )
        self.assertNotEqual(session.refresh_token_hash, response.data["refresh_token"])
        self.assertIsNone(session.revoked_at)

        payload = jwt.decode(
            response.data["access_token"], options={"verify_signature": False}
        )
        self.assertEqual(payload["session_id"], str(session.session_id))

    def test_login_without_tab_id_stores_empty_hash(self):
        response = self.anon.post(
            LOGIN_URL, {"username": "userA", "password": PASSWORD}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        session = UserSession.objects.get(session_id=response.data["session_id"])
        self.assertEqual(session.tab_id_hash, hash_tab_id(""))

    def test_every_login_creates_separate_session_same_user(self):
        first = login(self.anon, "userA", tab_id="tab-1")
        second = login(self.anon, "userA", tab_id="tab-2")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(first.data["session_id"], second.data["session_id"])
        self.assertEqual(
            UserSession.objects.filter(user_id=self.user_a).count(), 2
        )
        self.assertIn("access_token", first.data)
        self.assertIn("access_token", second.data)

    def test_wrong_password_unknown_user_and_inactive_user_rejected(self):
        wrong_password = self.anon.post(
            LOGIN_URL, {"username": "userA", "password": "wrong"}, format="json"
        )
        self.assertEqual(wrong_password.status_code, 401, wrong_password.data)
        self.assertEqual(wrong_password.data["detail"], "Incorrect password")
        self.assertEqual(wrong_password.data["code"], "incorrect_password")

        unknown_user = self.anon.post(
            LOGIN_URL, {"username": "nobody", "password": PASSWORD}, format="json"
        )
        self.assertEqual(unknown_user.status_code, 401, unknown_user.data)
        self.assertEqual(unknown_user.data["detail"], "Username not found")
        self.assertEqual(unknown_user.data["code"], "username_not_found")

        inactive = make_user("inactiveUser", is_active=False)
        response = login(self.anon, "inactiveUser")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["detail"], "Invalid username or password.")
        self.assertEqual(response.data["code"], "invalid_credentials")

        inactive_wrong_password = login(
            self.anon, "inactiveUser", password="wrong"
        )
        self.assertEqual(inactive_wrong_password.status_code, 401)
        self.assertEqual(
            inactive_wrong_password.data["detail"], "Invalid username or password."
        )
        self.assertEqual(
            inactive_wrong_password.data["code"], "invalid_credentials"
        )
        self.assertEqual(UserSession.objects.filter(user_id=inactive).count(), 0)

    def test_login_rejects_missing_or_blank_credentials_with_specific_messages(self):
        cases = (
            ({}, "Username and password are required"),
            ({"username": "", "password": PASSWORD}, "Username is required"),
            ({"username": "   ", "password": PASSWORD}, "Username is required"),
            ({"username": "userA", "password": ""}, "Password is required"),
        )

        for payload, expected_message in cases:
            with self.subTest(payload=payload):
                response = self.anon.post(LOGIN_URL, payload, format="json")
                self.assertEqual(response.status_code, 400, response.data)
                self.assertEqual(
                    response.data["non_field_errors"][0], expected_message
                )

    def test_login_does_not_trim_password(self):
        role = self.user_a.role_id
        padded_password_user = User.objects.create(
            username="paddedPassword",
            email="padded-password@example.com",
            password_hash=make_password(" secret123 "),
            role_id=role,
        )

        response = self.anon.post(
            LOGIN_URL,
            {"username": padded_password_user.username, "password": " secret123 "},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            UserSession.objects.filter(user_id=padded_password_user).count(), 1
        )

    # -- /me -----------------------------------------------------------
    def test_me_restores_each_tabs_own_user(self):
        login_a = login(self.anon, "userA", tab_id="tab-a")
        login_b = login(self.anon, "userB", tab_id="tab-b")

        me_a = client_with(login_a.data["access_token"]).get(ME_URL)
        me_b = client_with(login_b.data["access_token"]).get(ME_URL)
        self.assertEqual(me_a.status_code, 200, me_a.data)
        self.assertEqual(me_b.status_code, 200, me_b.data)
        self.assertEqual(me_a.data["username"], "userA")
        self.assertEqual(me_b.data["username"], "userB")

    def test_me_without_or_with_invalid_token_is_401(self):
        self.assertEqual(APIClient().get(ME_URL).status_code, 401)

        invalid = APIClient()
        invalid.credentials(HTTP_AUTHORIZATION="Bearer not-a-token")
        self.assertEqual(invalid.get(ME_URL).status_code, 401)

    def test_bare_jwt_without_session_claim_is_rejected(self):
        token = str(AccessToken.for_user(self.user_a))
        response = client_with(token).get(ME_URL)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["code"], "session_revoked")

    # -- refresh / rotation / reuse ------------------------------------
    def test_refresh_rotates_tokens(self):
        login_response = login(self.anon, "userA")
        old_refresh = login_response.data["refresh_token"]

        response = self.anon.post(
            REFRESH_URL, {"refresh_token": old_refresh}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotEqual(response.data["refresh_token"], old_refresh)
        self.assertEqual(response.data["session_id"], login_response.data["session_id"])

        session = UserSession.objects.get(session_id=response.data["session_id"])
        self.assertEqual(
            session.previous_refresh_token_hash, hash_refresh_token(old_refresh)
        )
        self.assertEqual(
            session.refresh_token_hash,
            hash_refresh_token(response.data["refresh_token"]),
        )

        me = client_with(response.data["access_token"]).get(ME_URL)
        self.assertEqual(me.status_code, 200)

    def test_reused_old_refresh_token_revokes_session(self):
        login_response = login(self.anon, "userA")
        old_refresh = login_response.data["refresh_token"]
        rotated = self.anon.post(
            REFRESH_URL, {"refresh_token": old_refresh}, format="json"
        )
        self.assertEqual(rotated.status_code, 200)

        reuse = self.anon.post(
            REFRESH_URL, {"refresh_token": old_refresh}, format="json"
        )
        self.assertEqual(reuse.status_code, 401)
        self.assertEqual(reuse.data["code"], "refresh_reuse_detected")

        session = UserSession.objects.get(
            session_id=login_response.data["session_id"]
        )
        self.assertIsNotNone(session.revoked_at)

        # Even the latest refresh token and access token are now dead.
        latest = self.anon.post(
            REFRESH_URL,
            {"refresh_token": rotated.data["refresh_token"]},
            format="json",
        )
        self.assertEqual(latest.status_code, 401)
        self.assertEqual(latest.data["code"], "session_revoked")
        self.assertEqual(
            client_with(rotated.data["access_token"]).get(ME_URL).status_code, 401
        )

    def test_double_submit_of_same_refresh_token_second_is_reuse(self):
        # Simulates the losing request of a concurrent refresh race: the
        # row lock serializes rotation, so the second submit sees the
        # rotated-out token as previous and the session is revoked.
        login_response = login(self.anon, "userA")
        refresh = login_response.data["refresh_token"]
        first = self.anon.post(REFRESH_URL, {"refresh_token": refresh}, format="json")
        second = self.anon.post(REFRESH_URL, {"refresh_token": refresh}, format="json")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 401)
        session = UserSession.objects.get(
            session_id=login_response.data["session_id"]
        )
        self.assertIsNotNone(session.revoked_at)

    def test_refresh_invalid_or_missing_token_rejected(self):
        response = self.anon.post(
            REFRESH_URL, {"refresh_token": "garbage"}, format="json"
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["code"], "invalid_refresh")

        missing = self.anon.post(REFRESH_URL, {}, format="json")
        self.assertEqual(missing.status_code, 400)

    def test_refresh_does_not_update_last_login(self):
        login_response = login(self.anon, "userA")
        self.user_a.refresh_from_db()
        self.assertIsNotNone(self.user_a.last_login)

        User.objects.filter(pk=self.user_a.pk).update(last_login=None)
        response = self.anon.post(
            REFRESH_URL,
            {"refresh_token": login_response.data["refresh_token"]},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.user_a.refresh_from_db()
        self.assertIsNone(self.user_a.last_login)

    # -- logout / revocation independence ------------------------------
    def test_logout_revokes_only_current_session(self):
        first = login(self.anon, "userA", tab_id="tab-1")
        second = login(self.anon, "userA", tab_id="tab-2")
        login_b = login(self.anon, "userB", tab_id="tab-b")

        client_one = client_with(first.data["access_token"])
        self.assertEqual(client_one.post(LOGOUT_URL).status_code, 200)

        session_one = UserSession.objects.get(session_id=first.data["session_id"])
        session_two = UserSession.objects.get(session_id=second.data["session_id"])
        self.assertIsNotNone(session_one.revoked_at)
        self.assertIsNone(session_two.revoked_at)

        self.assertEqual(client_one.get(ME_URL).status_code, 401)
        self.assertEqual(
            client_with(second.data["access_token"]).get(ME_URL).status_code, 200
        )
        self.assertEqual(
            client_with(login_b.data["access_token"]).get(ME_URL).status_code, 200
        )

        # Second tab can still refresh independently.
        refreshed = self.anon.post(
            REFRESH_URL,
            {"refresh_token": second.data["refresh_token"]},
            format="json",
        )
        self.assertEqual(refreshed.status_code, 200)

    def test_revoked_session_access_token_rejected(self):
        login_response = login(self.anon, "userA")
        UserSession.objects.filter(
            session_id=login_response.data["session_id"]
        ).update(revoked_at=timezone.now())
        response = client_with(login_response.data["access_token"]).get(ME_URL)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["code"], "session_revoked")

    def test_expired_session_rejected_and_other_session_unaffected(self):
        first = login(self.anon, "userA", tab_id="tab-1")
        second = login(self.anon, "userA", tab_id="tab-2")

        UserSession.objects.filter(session_id=first.data["session_id"]).update(
            refresh_expires_at=timezone.now() - timedelta(minutes=1),
            absolute_expires_at=timezone.now() - timedelta(minutes=1),
        )

        expired_me = client_with(first.data["access_token"]).get(ME_URL)
        self.assertEqual(expired_me.status_code, 401)
        self.assertEqual(expired_me.data["code"], "session_expired")

        expired_refresh = self.anon.post(
            REFRESH_URL,
            {"refresh_token": first.data["refresh_token"]},
            format="json",
        )
        self.assertEqual(expired_refresh.status_code, 401)
        self.assertEqual(expired_refresh.data["code"], "session_expired")

        self.assertEqual(
            client_with(second.data["access_token"]).get(ME_URL).status_code, 200
        )

    def test_access_token_carries_configured_short_lifetime(self):
        _session, access_token, _refresh = create_session(self.user_a)
        payload = jwt.decode(access_token, options={"verify_signature": False})
        lifetime_minutes = (payload["exp"] - payload["iat"]) / 60
        self.assertEqual(
            lifetime_minutes, settings.PER_TAB_ACCESS_TOKEN_MINUTES
        )

    # -- audit + purge --------------------------------------------------
    def test_login_and_logout_write_audit_log(self):
        login_response = login(self.anon, "userA")
        self.assertEqual(login_response.status_code, 200)
        self.assertTrue(AuditLog.objects.filter(action="LOGIN").exists())

        client_with(login_response.data["access_token"]).post(LOGOUT_URL)
        self.assertTrue(AuditLog.objects.filter(action="LOGOUT").exists())

    def test_purge_expired_sessions_command(self):
        active = login(self.anon, "userA", tab_id="tab-active")
        expired = login(self.anon, "userA", tab_id="tab-expired")
        UserSession.objects.filter(
            session_id=expired.data["session_id"]
        ).update(absolute_expires_at=timezone.now() - timedelta(days=1))

        call_command("purge_expired_sessions")

        self.assertTrue(
            UserSession.objects.filter(
                session_id=active.data["session_id"]
            ).exists()
        )
        self.assertFalse(
            UserSession.objects.filter(
                session_id=expired.data["session_id"]
            ).exists()
        )

    def test_login_username_is_case_insensitive(self):
        from apps.accounts.backends import CommonUserBackend

        for variant in ("usera", "USERA", "  UsErA  "):
            res = login(self.anon, variant, tab_id=f"tab-{variant.strip()}")
            self.assertEqual(res.status_code, 200, res.data)
            self.assertEqual(res.data["user"]["username"], "userA")

        backend = CommonUserBackend()
        self.assertEqual(
            backend.authenticate(None, username="USERA", password=PASSWORD),
            self.user_a,
        )
