"""Only fixed failure categories and phase markers, never raw SSM output."""
import json
import re
import sys

PHASES = (
    ("lock", "==> Waiting for the production host deployment lock"),
    ("root", "==> Production app root: "),
    ("scope", "==> Resolved deployment scope: "),
    ("capacity", "CREDX_HOST_CAPACITY "),
    ("rollback_source", "==> Verified checked-out sources after production rollback"),
    ("bridge_ready", "CREDX_RECOVERY_GATEWAY start ok"),
    ("source_synced", "==> Exact source sync: "),
    ("canonical_ready", "CREDX_RECOVERY_GATEWAY canonical ok"),
    ("release_complete", "==> EC2 deployment total: "),
)
REASONS = (
    ("storage_blocked", r"STORAGE_BLOCKED:"),
    ("lock_timeout", r"Timed out waiting for the production host deployment lock"),
    ("dirty_staged_source", r"changes staged for commit"),
    ("git_auth", r"fatal: (?:Authentication failed|could not read Username|could not read Password)|Permission denied \(publickey\)"),
    ("git_unreachable", r"fatal: unable to access|Could not resolve host|Failed to connect to"),
    ("git_object_missing", r"fatal: (?:Not a valid object name|bad object|invalid object name|reference is not a tree)"),
    ("git_index_lock", r"Unable to create .*index\.lock"),
    ("financial_services_active", r"Refusing recovery deployment: .* is not confirmed stopped"),
    ("unreviewed_prestart", r"Unreviewed pre-start hooks block contained promotion"),
    ("recovery_mode_unknown", r"Explicit runtime recovery mode unavailable|Active runtime PID unavailable"),
    ("audit_guard", r"Audit requires the complete stored-only recovery flag pair|Audit activation requires a separate verified gate|Audit spend must stay disabled|Unknown audit activation flag"),
    ("rollback_blocked", r"ROLLBACK_BLOCKED:|GATEWAY_ROLLBACK_BLOCKED:"),
    ("backend_readiness", r"Backend readiness did not return HTTP 200"),
    ("permission_denied", r"Permission denied|Operation not permitted"),
    ("no_space", r"No space left on device"),
    ("command_not_found", r"command not found"),
    ("artifact_missing", r"No such file or directory"),
)

def report(invocation):
    if not isinstance(invocation, dict) or invocation.get("DocumentName") != "CredXDeployRelease":
        raise ValueError("not a Cred-X release invocation")
    status = invocation.get("Status")
    if status not in ("Failed", "TimedOut", "Cancelled", "Cancelling"):
        raise ValueError("not a failed Cred-X release invocation")
    stdout = invocation.get("StandardOutputContent")
    stderr = invocation.get("StandardErrorContent")
    stdout = stdout if isinstance(stdout, str) else ""
    stderr = stderr if isinstance(stderr, str) else ""
    output = (stdout + "\n" + stderr)[:65536]
    phases = [key for key, marker in PHASES if any(line.startswith(marker) for line in stdout.splitlines())]
    reasons = [key for key, pattern in REASONS if re.search(pattern, output, re.IGNORECASE)]
    response_code = invocation.get("ResponseCode")
    return {"status": status, "response_code": response_code if type(response_code) is int and -1 <= response_code <= 255 else None,
            "last_observed_phase": phases[-1] if phases else "unavailable",
            "failure_categories": reasons or ["unclassified"],
            "stdout_present": bool(stdout), "stderr_present": bool(stderr)}

def main():
    try:
        result = report(json.load(sys.stdin))
    except (ValueError, TypeError, OSError):
        # Do not echo a parser error containing untrusted raw input.
        print("CREDX_DEPLOY_FAILURE_EVIDENCE unavailable")
        raise SystemExit(1)
    print("CREDX_DEPLOY_FAILURE_EVIDENCE " + json.dumps(result, sort_keys=True))

if __name__ == "__main__":
    main()
