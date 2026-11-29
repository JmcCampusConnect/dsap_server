"""
Scoped throttles for notification administrative actions.
"""

from rest_framework.throttling import UserRateThrottle


class NotificationTestThrottle(UserRateThrottle):
    """Authenticated, per-user throttle for expensive/ side-effecting actions.

    Applied to template ``preview`` and ``send-test`` so a single admin session
    cannot trigger unbounded SMTP sends or rendering. The rate is configured via
    ``DEFAULT_THROTTLE_RATES['notification_test']`` (env:
    ``NOTIFICATION_TEST_THROTTLE_RATE``).
    """

    scope = "notification_test"