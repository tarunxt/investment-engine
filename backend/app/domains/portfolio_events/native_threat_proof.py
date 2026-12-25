"""Opaque, request-scoped proofs for the account-authorized native worker."""

from hashlib import sha256
import re
from uuid import UUID

BRANCH = "native-threat-relay-receipts"
HEADER = "X-CredX-Native-Request"
ATTEMPT_HEADER = "X-CredX-Native-Attempt"
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}")


def receipt_path(request_id: UUID, attempt: int) -> str:
    key = sha256(f"credx-native-threat/request/v1/{request_id}/{attempt}".encode()).hexdigest()
    return f"receipts/{key}.sha256"


def worker_digest(request_id: UUID, attempt: int, token: str) -> str:
    return sha256(f"credx-native-threat/proof/v1/{request_id}/{attempt}/{token}".encode()).hexdigest()
