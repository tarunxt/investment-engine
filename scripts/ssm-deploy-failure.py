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
    ("frontend_handoff_outstanding", r"Previous frontend handoff is outstanding; preserve both runtime slots"),
    ("frontend_handoff_port_busy", r"Frontend bridge port already in use|Bridge listener still active; retaining handoff receipt"),
    ("frontend_handoff_upstream", r"Unexpected frontend upstream; refused to change routing|Unexpected active Nginx configuration|No verified enabled frontend Nginx upstream; refusing restart|Unexpected rollback upstream"),
    ("frontend_handoff_runtime", r"Prior immutable standalone runtime is unavailable|Frontend handoff requires an immutable standalone rollback slot|Node runtime missing|No runnable frontend build"),
    ("frontend_handoff_memory", r"Insufficient spare memory for verified frontend handoff"),
    ("frontend_handoff_canonical_readiness", r"Canonical frontend is not ready|Canonical frontend is not verified; keeping bridge|Canonical frontend not verified; keeping bridge|Frontend probe failed"),
    ("frontend_handoff_bridge_readiness", r"Old frontend bridge failed readiness|Rollback bridge not verified; cannot safely switch"),
    ("frontend_handoff_nginx_drain", r"Old Nginx workers did not drain|Could not identify Nginx workers|Nginx not running"),
    # Classify only fixed systemd error fragments. Never print the unit command,
    # environment, arbitrary stderr, or host paths.
    ("frontend_handoff_unit_exists", r"Failed to start transient service unit:.*?(?:already exists|already loaded|unit .*? exists)"),
    ("frontend_handoff_unit_property", r"(?:Unknown assignment|Unknown lvalue|Unknown property|Failed to set (?:unit )?properties|Invalid (?:unit )?property)"),
    ("frontend_handoff_unit_name", r"(?:Invalid unit name|Unit name .*? is not valid|not a valid unit name)"),
    ("frontend_handoff_unit_user", r"(?:Failed to determine user credentials|Failed to resolve user|Failed to resolve group|Failed at step USER|Failed at step GROUP|status=217/USER|status=216/GROUP)"),
    ("frontend_handoff_unit_exec", r"(?:Failed at step EXEC|status=203/EXEC|Failed to execute command)"),
    ("frontend_handoff_unit_bus", r"(?:Failed to connect to bus|Failed to connect to system bus)"),
    ("frontend_handoff_unit_denied", r"Failed to start transient service unit:.*?(?:Access denied|Permission denied|Operation not permitted)"),
    ("frontend_handoff_unit_resources", r"(?:Failed to start transient service unit:.*?(?:No space left|Cannot allocate memory|Resource temporarily unavailable)|Failed to create cgroup)"),
    ("frontend_handoff_unit_not_found", r"(?:Unit .*? not found|Unit .*? could not be found|Unit .*? not loaded)"),
    ("frontend_handoff_unit", r"Cannot verify bridge unit state|Failed to start transient service unit|Failed to connect to bus|Failed to start investor-deploy-frontend-bridge"),
    ("frontend_handoff_http_error", r"urllib\.error\.HTTPError: HTTP Error (?:401|403|404|429|500|502|503|504)\b"),
    ("frontend_handoff_connection", r"urllib\.error\.URLError: .*?(?:Connection refused|timed out)|TimeoutError: timed out"),
    ("frontend_fingerprint_unavailable", r"Frontend fingerprint unavailable|The active frontend is not serving the expected build: expected=[a-f0-9]{40} actual=<missing>"),
    ("frontend_fingerprint_mismatch", r"The active frontend is not serving the expected build: expected=[a-f0-9]{40} actual=[a-f0-9]{40}\b"),
    ("frontend_candidate_not_ready", r"Frontend candidate build is not ready for promotion|Refusing frontend promotion because no validated rollback runtime is available|Frontend promotion pointer mismatch|Frontend build slot is incomplete"),
    ("frontend_rollback_blocked", r"Frontend rollback bridge not verified|Rollback frontend not verified; bridge retained|Frontend handoff state missing during rollback|CRITICAL: deployment failed and its rollback protections could not be fully verified"),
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

# The redeploy timing summary includes attempted phases, even if they failed.
# Never mistake a timing row for successful completion or the rollback gateway
# for the forward promotion. Reject unknown phase labels and arbitrary output.
TIMING_PHASES = frozenset((
    "environment-validation", "source-sync", "configuration",
    "frontend-candidate-preparation", "frontend-artifact-extraction",
    "frontend-candidate-verification", "backend-service-restart",
    "backend-smoke-tests", "frontend-service-restart", "frontend-fingerprint",
    "frontend-smoke-tests", "frontend-rollback", "ec2-deploy-total",
))

FRONTEND_RECEIPTS = (
    ("bridge_ready", r"CREDX_FRONTEND_HANDOFF bridge_ready [a-f0-9]{40}"),
    ("canonical_ready", r"CREDX_FRONTEND_HANDOFF canonical_ready [a-f0-9]{40}"),
    ("bridge_drained", r"CREDX_FRONTEND_HANDOFF bridge_drained"),
    ("fingerprint_verified", r"==> Active frontend fingerprint verified: [a-f0-9]{40}"),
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
    attempted = []
    for line in stdout.splitlines():
        match = re.fullmatch(r"INVESTOR_DEPLOY_TIMING\t([a-z0-9-]+)\t([0-9]{1,6})", line)
        if match and match[1] in TIMING_PHASES:
            attempted.append(match[1])
    frontend_receipts = [key for key, pattern in FRONTEND_RECEIPTS
                         if any(re.fullmatch(pattern, line) for line in stdout.splitlines())]
    response_code = invocation.get("ResponseCode")
    # The retained-bridge driver deliberately returns 1 after recovering only
    # the previous release. Distinguish its exact paired receipts from a real
    # promotion failure; never report a successful new release or mask errors.
    if (status == "Failed" and type(response_code) is int and response_code == 1
            and "rollback_source" in phases and not reasons
            and not any(p in phases for p in ("bridge_ready", "source_synced", "canonical_ready", "release_complete"))
            and not frontend_receipts
            and "CREDX_RECOVERY_GATEWAY recover-retained ok" in stdout.splitlines()
            and "RECOVERED_PREVIOUS_RELEASE: canonical routing restored; new promotion intentionally not started." in stderr.splitlines()):
        phases.append("retained_recovery_complete")
        reasons.append("recovery_only_exit")
    return {"status": status, "response_code": response_code if type(response_code) is int and -1 <= response_code <= 255 else None,
            "last_observed_phase": phases[-1] if phases else "unavailable",
            "attempted_timing_phases": list(dict.fromkeys(attempted)),
            "frontend_receipts": frontend_receipts,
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
