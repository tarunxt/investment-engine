"""Allowlisted, read-only production capacity evidence; never prints unit/env/config contents."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

PREFIX = "CREDX_HOST_CAPACITY "
UNITS = ("investor-backend", "investor-recovery-analysis", "investor-frontend", "nginx")
STATES = {"active", "inactive", "failed", "activating", "deactivating", "reloading", "unknown"}
KEYS = ("cpu_count", "memory_total_kib", "memory_available_kib", "swap_total_kib",
        "swap_free_kib", "disk_available_kib", "load_1m_milli", "backend_ready_http",
        "nginx_backend_servers", "nginx_backend_loopback_8000", "nginx_backend_direct_8000")
UNIT_KEYS = ("memory_current_bytes", "memory_peak_bytes", "tasks_current", "prestart_present")


def command(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=5, check=False)
        return result.stdout if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None


def uint(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        value = int(value)
    return value if type(value) is int and 0 <= value < 2**63 else None


def unit(name):
    # Only query fixed properties; never expose ExecStartPre content or process environment.
    raw = command("systemctl", "show", name, "--property=ActiveState,MemoryCurrent,MemoryPeak,TasksCurrent,ExecStartPre")
    values = dict(line.split("=", 1) for line in (raw or "").splitlines() if "=" in line)
    return {"state": values.get("ActiveState") if values.get("ActiveState") in STATES else "unknown",
            "memory_current_bytes": uint(values.get("MemoryCurrent")),
            "memory_peak_bytes": uint(values.get("MemoryPeak")),
            "tasks_current": uint(values.get("TasksCurrent")),
            "prestart_present": int(bool(values["ExecStartPre"])) if "ExecStartPre" in values else None}


def topology(raw):
    # nginx -T output can contain private configuration. Only derive counts for the
    # named Cred-X upstream and direct loopback references; never return its text.
    if raw is None:
        return (None, None, None)
    text = re.sub(r"(?m)#.*$", "", raw)
    blocks = re.findall(r"\bupstream\s+investor_backend\s*\{([^{}]*)\}", text)
    servers = re.findall(r"\bserver\s+([^\s;]+)[^;]*;", "\n".join(blocks))
    return (len(servers), sum(s == "127.0.0.1:8000" for s in servers),
            len(re.findall(r"\bproxy_pass\s+http://127\.0\.0\.1:8000(?:[/;\s])", text)))


def capture(root):
    memory = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        if match := re.fullmatch(r"(MemTotal|MemAvailable|SwapTotal|SwapFree):\s+([0-9]+)\s+kB", line):
            memory[match[1]] = uint(match[2])
    disk = os.statvfs(root)
    backends, loopback, direct = topology(command("nginx", "-T"))
    status = uint(command("curl", "-s", "--noproxy", "*", "--max-time", "3", "-o", "/dev/null",
                          "-w", "%{http_code}", "http://127.0.0.1:8000/health/ready"))
    return {"version": 1, "cpu_count": uint(os.cpu_count()),
            "memory_total_kib": memory.get("MemTotal"), "memory_available_kib": memory.get("MemAvailable"),
            "swap_total_kib": memory.get("SwapTotal"), "swap_free_kib": memory.get("SwapFree"),
            "disk_available_kib": uint(disk.f_bavail * disk.f_frsize // 1024),
            "load_1m_milli": uint(round(os.getloadavg()[0] * 1000)),
            "backend_ready_http": status if status and 100 <= status <= 599 else None,
            "nginx_backend_servers": backends, "nginx_backend_loopback_8000": loopback,
            "nginx_backend_direct_8000": direct, "units": {name: unit(name) for name in UNITS}}


def validated(report):
    # Exact schema and numeric/enum allowlist. Untrusted output is not echoed.
    if not isinstance(report, dict) or set(report) != {"version", "units", *KEYS} or type(report["version"]) is not int or report["version"] != 1:
        return None
    if not isinstance(report["units"], dict) or set(report["units"]) != set(UNITS):
        return None
    for k in KEYS:
        if report[k] is not None and (type(report[k]) is not int or uint(report[k]) is None):
            return None
    for details in report["units"].values():
        if not isinstance(details, dict) or set(details) != {"state", *UNIT_KEYS} or details["state"] not in STATES:
            return None
        if any(details[k] is not None and (type(details[k]) is not int or uint(details[k]) is None) for k in UNIT_KEYS):
            return None
        if details["prestart_present"] not in (None, 0, 1):
            return None
    return report


def extract(lines):
    records = []
    for line in lines:
        if not line.startswith(PREFIX):
            continue
        if len(line) > 4096:
            return None
        try:
            records.append(validated(json.loads(line[len(PREFIX):])))
        except (ValueError, TypeError):
            return None
    # Exactly one preflight receipt; do not silently select a duplicate.
    return records[0] if len(records) == 1 else None


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)
    c = sub.add_parser("capture")
    c.add_argument("root")
    e = sub.add_parser("extract")
    e.add_argument("source")
    e.add_argument("output")
    args = parser.parse_args()
    if args.mode == "capture":
        try:
            report = validated(capture(args.root))
        except (OSError, ValueError, TypeError):
            report = None
        print(PREFIX + json.dumps(report, sort_keys=True, separators=(",", ":")))
    else:
        src = Path(args.source)
        with src.open() if src.is_file() else open(os.devnull) as fh:
            report = extract(fh)
        Path(args.output).write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
        print("Cred-X capacity preflight: " + (json.dumps(report, sort_keys=True) if report else "unavailable"))


if __name__ == "__main__":
    main()
