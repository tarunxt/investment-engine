"""Native public PDF text extraction without a runtime package installation.

Untrusted bytes are parsed only in a bounded child process. No credentials,
network fetches, OCR, timestamp inference, or model calls are needed here.
"""
import os
from pathlib import Path
import subprocess
import sys

MAX_INPUT = 2_000_000
MAX_OUTPUT = 450_000
MAX_PAGES = 30
# Reviewed pure-Python source and BSD license shipped in the same source
# release. Recovery deliberately does not mutate its existing virtualenv.
PARSER_VERSION = "6.21.4"
PARSER_BUNDLE_SHA256 = "839b6544a2382a03b8a5eddad590c0539209b3bea1980e8943358cfac5a05887"
PARSER_BUNDLE = Path(__file__).resolve().parent / "vendor" / f"pypdf-{PARSER_VERSION}-source.zip"


def extract_pdf_text(raw):
    if not isinstance(raw, bytes) or not raw.startswith(b"%PDF-") or len(raw) > MAX_INPUT:
        return ""
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-S", str(Path(__file__).resolve())],
            input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True,
            # Do not pass application credentials or other inherited settings.
            env={"PATH": os.defpath, "LANG": "C.UTF-8"},
        )
        if len(result.stdout) <= MAX_OUTPUT:
            return result.stdout.decode("utf-8").strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    return ""


def _child():
    # Production and CI are Linux. Fail closed if process limits cannot be set.
    import hashlib
    import io
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (3, 4))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # No site-packages access, no fallback downloads, and no side effects
    # outside this child. A missing or altered bundle fails closed.
    with PARSER_BUNDLE.open("rb") as handle:
        bundle_bytes = handle.read(1_000_001)
    if len(bundle_bytes) > 1_000_000 or hashlib.sha256(bundle_bytes).hexdigest() != PARSER_BUNDLE_SHA256:
        return 1
    sys.path.insert(0, str(PARSER_BUNDLE))
    import pypdf
    if pypdf.__version__ != PARSER_VERSION or not str(pypdf.__file__).startswith(str(PARSER_BUNDLE) + "/"):
        return 1
    from pypdf import PdfReader

    raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT or not raw.startswith(b"%PDF-"):
        return 1
    reader = PdfReader(io.BytesIO(raw), strict=True)
    if reader.is_encrypted or not 0 < len(reader.pages) <= MAX_PAGES:
        return 1
    pieces, size = [], 0
    for page in reader.pages:
        part = (page.extract_text() or "").strip().encode("utf-8")
        size += len(part) + 1
        if size > MAX_OUTPUT:
            return 1
        pieces.append(part)
    result = b"\n".join(pieces).strip()
    if not result:
        return 1
    sys.stdout.buffer.write(result)
    return 0


if __name__ == "__main__":
    try:
        status = _child()
    except Exception:
        status = 1
    sys.exit(status)
