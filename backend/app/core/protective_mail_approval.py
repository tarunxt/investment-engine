"""One-date owner-approved non-incident test admission; never a recurring permission."""
from datetime import UTC, datetime

APPROVAL_FROM = datetime(2026, 12, 24, 18, 30, tzinfo=UTC)
APPROVAL_UNTIL = datetime(2026, 12, 25, 18, 30, tzinfo=UTC)


def mail_test_authorized(now=None):
    now = now or datetime.now(UTC)
    return APPROVAL_FROM <= now < APPROVAL_UNTIL
