"""Validate a matching fixed host diagnostic receipt; never echo raw SSM output."""
import datetime
import json
import re
import sys

PREFIX = "CREDX_HOST_DIAGNOSTICS "
UNITS = ("investor-backend.service", "investor-recovery-analysis.service",
         "investor-deploy-read-bridge.service", "investor-frontend.service",
         "investor-deploy-frontend-bridge.service")
ENUMS = {
    "LoadState": {"loaded", "not-found", "error", "masked", "bad-setting", "stub"},
    "ActiveState": {"active", "inactive", "failed", "activating", "deactivating", "reloading", "maintenance", "refreshing"},
    "SubState": {"running", "dead", "failed", "exited", "start", "start-pre", "start-post", "stop", "stop-sigterm", "stop-sigkill", "stop-post", "final-sigterm", "final-sigkill", "auto-restart", "auto-restart-queued", "reload", "cleaning", "condition"},
    "Result": {"success", "exit-code", "signal", "core-dump", "watchdog", "timeout", "resources", "protocol", "start-limit-hit", "oom-kill", "exec-condition", "skip-condition"},
}
INTEGER_FIELDS = ("ExecMainCode", "ExecMainStatus", "MainPID")
PROBES = ("canonical", "backend_bridge", "gateway", "frontend", "frontend_bridge")
CATEGORIES = {"import_failure", "database_connection_failure", "schema_failure",
              "port_conflict", "memory_failure", "permission_failure",
              "startup_failure", "traceback_present"}


def require(condition):
    if not condition:
        raise ValueError("invalid diagnostic evidence")


def exact_dict(value, fields):
    require(type(value) is dict and set(value) == set(fields))


def valid_enum(value, values):
    return value is None or type(value) is str and value in values


def valid_integer(value, low, high):
    return value is None or type(value) is int and low <= value <= high


def valid_sha(value):
    return value is None or type(value) is str and re.fullmatch(r"[a-f0-9]{40}", value) is not None


def read_receipt(output, now=None):
    require(type(output) is str and len(output) < 16384)
    lines = output.splitlines()
    require(len(lines) == 1 and lines[0].startswith(PREFIX))
    data = json.loads(lines[0][len(PREFIX):])
    exact_dict(data, ("schema", "observed_at", "units", *PROBES, "checkout_sha", "journal"))
    require(type(data["schema"]) is int and data["schema"] == 1)
    value = data["observed_at"]
    require(type(value) is str and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", value))
    observed = datetime.datetime.fromisoformat(value)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    require(-60 <= (now - observed).total_seconds() <= 600)
    require(valid_sha(data["checkout_sha"]))
    exact_dict(data["units"], UNITS)
    for unit in UNITS:
        fields = data["units"][unit]
        exact_dict(fields, (*ENUMS, *INTEGER_FIELDS, "observed"))
        require(type(fields["observed"]) is bool)
        for key, values in ENUMS.items():
            require(valid_enum(fields[key], values))
        for key in INTEGER_FIELDS:
            require(valid_integer(fields[key], 0, 2147483647))
    for key in PROBES:
        probe = data[key]
        exact_dict(probe, ("http_status", "gateway_slot", "build_sha"))
        require(valid_integer(probe["http_status"], 100, 599))
        require(valid_enum(probe["gateway_slot"], {"canonical", "bridge"}) if key == "gateway" else probe["gateway_slot"] is None)
        require(valid_sha(probe["build_sha"]) if key in ("frontend", "frontend_bridge") else probe["build_sha"] is None)
        require(probe["build_sha"] is None or probe["http_status"] == 200)
        require(probe["gateway_slot"] is None or probe["http_status"] is not None)
    journal = data["journal"]
    exact_dict(journal, ("observed", "categories"))
    require(type(journal["observed"]) is bool)
    require(type(journal["categories"]) is list and all(type(x) is str and x in CATEGORIES for x in journal["categories"]))
    require(journal["categories"] == sorted(set(journal["categories"])))
    require(journal["observed"] or not journal["categories"])
    return data


def canonical_path_observed(data):
    """A narrow health observation, NOT release or rollback authorization."""
    return (
        data["canonical"]["http_status"] == 200
        and data["gateway"]["http_status"] == 200
        and data["gateway"]["gateway_slot"] == "canonical"
        and all(data["units"][unit]["observed"] and
                data["units"][unit]["ActiveState"] == "active"
                and data["units"][unit]["MainPID"] not in (None, 0)
                for unit in UNITS[:2])
        and data["frontend"]["http_status"] == 200
        and data["frontend"]["build_sha"] is not None
    )


def main():
    try:
        data = read_receipt(sys.stdin.read(16384))
    except (ValueError, TypeError, OSError, OverflowError):
        print("CREDX_HOST_DIAGNOSTICS unavailable: missing, stale or malformed receipt")
        raise SystemExit(1) from None
    # Echo only the validated fixed schema; even a compromised host cannot
    # inject arbitrary strings, journal output, URLs or environment data here.
    print(PREFIX + json.dumps(data, sort_keys=True))
    print("CREDX_CANONICAL_PATH_OBSERVED " + ("yes" if canonical_path_observed(data) else "no"))


if __name__ == "__main__":
    main()
