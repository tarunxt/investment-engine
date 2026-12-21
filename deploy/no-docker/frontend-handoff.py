#!/usr/bin/env python3
"""Temporary, loopback-only frontend handoff for immutable standalone releases.

Run as root from the existing deployment transaction. Never route a mutation
to both slots. Nginx reloads are graceful; do not stop a process while an old
worker could still deliver an in-flight request to it.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from urllib.request import urlopen

UNIT = "investor-deploy-frontend-bridge.service"
STATE = Path("/run/credx-frontend-handoff")
CANONICAL, BRIDGE = 3000, 3001
MIN_AVAILABLE_KIB = 3584 * 1024
UPSTREAM = re.compile(r"(upstream investor_frontend\s*\{\s*server 127\.0\.0\.1:)(3000|3001)(;\s*keepalive 16;\s*\})")


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def replace_upstream(config, before, after):
    matches = list(UPSTREAM.finditer(config))
    if len(matches) != 1 or matches[0].group(2) != str(before):
        raise RuntimeError("Unexpected frontend upstream; refused to change routing")
    match = matches[0]
    return config[:match.start(2)] + str(after) + config[match.end(2):]


def atomic_config(path, content):
    mode = path.stat().st_mode & 0o777
    fd, temp = tempfile.mkstemp(prefix=".credx-handoff-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def workers():
    pid = int(run("systemctl", "show", "nginx", "-p", "MainPID", "--value"))
    if pid <= 1:
        raise RuntimeError("Nginx not running")
    output = run("ps", "--ppid", str(pid), "-o", "pid=,args=")
    pids = {int(line.split(None, 1)[0]) for line in output.splitlines()
            if "nginx: worker process" in line}
    if not pids:
        raise RuntimeError("Could not identify Nginx workers")
    return pids


def wait_until(check, seconds, failure):
    deadline = time.monotonic() + seconds
    while True:
        try:
            if check():
                return
        except (OSError, ValueError, subprocess.SubprocessError, RuntimeError):
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError(failure)
        time.sleep(1)


def drain(previous):
    wait_until(lambda: not (workers() & previous), 90,
               "Old Nginx workers did not drain; leaving both frontends running")


def route(path, before, after):
    original = path.read_text()
    replacement = replace_upstream(original, before, after)
    previous = workers()
    atomic_config(path, replacement)
    try:
        run("nginx", "-t")
    except Exception:
        atomic_config(path, original)
        raise
    # A failed or interrupted reload is ambiguous. Preserve both processes,
    # including the old worker pool, until a later verified rollback.
    run("systemctl", "reload", "nginx")
    drain(previous)


def read_json(port, path):
    with urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as response:
        if response.status != 200:
            raise RuntimeError("Frontend probe failed")
        return json.load(response)


def fingerprint(port):
    value = read_json(port, "/api/runtime-fingerprint").get("build_sha", "")
    if not re.fullmatch(r"[a-f0-9]{40}", value):
        raise RuntimeError("Frontend fingerprint unavailable")
    return value


def healthy(port, sha):
    if fingerprint(port) != sha:
        return False
    with urlopen(f"http://127.0.0.1:{port}/login", timeout=3) as response:
        if response.status != 200:
            return False
    if not read_json(port, "/api/auth/csrf").get("csrfToken"):
        return False
    if not read_json(port, "/api/auth/providers"):
        return False
    read_json(port, "/backend-api/health/live")
    return True


def load_state():
    return json.loads((STATE / "receipt.json").read_text())


def idle():
    if STATE.exists() or subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0:
        raise RuntimeError("Previous frontend handoff is outstanding; preserve both runtime slots")
    if run("ss", "-H", "-ltn", f"sport = :{BRIDGE}"):
        raise RuntimeError("Frontend bridge port already in use")


def bridge_unit_state():
    """Inspect only the fixed, deployment-owned transient service."""
    result = subprocess.run(
        ["systemctl", "show", "--all", UNIT, "-p", "LoadState", "-p", "ActiveState",
         "-p", "Transient", "-p", "MainPID", "-p", "ControlPID", "-p", "Job"],
        capture_output=True, text=True)
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if fields.get("LoadState") == "not-found":
        return None
    if result.returncode or fields.keys() != {
        "LoadState", "ActiveState", "Transient", "MainPID", "ControlPID", "Job"
    }:
        raise RuntimeError("Cannot verify frontend bridge unit identity")
    return fields


def collect_stale_bridge():
    # Only call after confirming canonical config/fingerprint/readiness, under
    # the existing deployment lock. Never stop or reset an outstanding bridge.
    idle()
    fields = bridge_unit_state()
    if fields is None:
        return
    if (fields["LoadState"] != "loaded" or fields["Transient"] != "yes"
            or fields["ActiveState"] not in ("inactive", "failed")
            or fields["MainPID"] != "0" or fields["ControlPID"] != "0"
            or fields["Job"] not in ("", "0")):
        raise RuntimeError("Frontend bridge unit is not verified idle and transient")
    if fields["ActiveState"] == "failed":
        # Failed transient units can remain pinned by systemd until reset.
        # Reset only the deployment-owned, non-running service; never a
        # canonical service or a live listener.
        run("systemctl", "reset-failed", UNIT)
    wait_until(lambda: bridge_unit_state() is None, 15,
               "Previous frontend bridge unit was not collected")
    idle()
    print("CREDX_FRONTEND_HANDOFF stale_unit_collected", flush=True)


def start(path, runtime, user, env_file):
    idle()
    path = path.resolve(strict=True)
    if not path.is_relative_to(Path("/etc/nginx")) or not path.is_file():
        raise RuntimeError("Unexpected active Nginx configuration")
    replace_upstream(path.read_text(), CANONICAL, BRIDGE)
    runtime = runtime.resolve(strict=True)
    if not (runtime / "server.js").is_file() or not (runtime / ".next" / "BUILD_ID").is_file():
        raise RuntimeError("Prior immutable standalone runtime is unavailable")
    available = re.search(r"^MemAvailable:\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.M)
    if not available or int(available.group(1)) < MIN_AVAILABLE_KIB:
        raise RuntimeError("Insufficient spare memory for verified frontend handoff")
    old_sha = fingerprint(CANONICAL)
    if not healthy(CANONICAL, old_sha):
        raise RuntimeError("Canonical frontend is not ready")
    collect_stale_bridge()
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node runtime missing")
    STATE.mkdir(mode=0o700)
    (STATE / "receipt.json").write_text(json.dumps({"config": str(path), "sha": old_sha}))
    run("systemd-run", "--collect", "--unit", UNIT, "--uid", user, "--gid", user,
        "--property", f"WorkingDirectory={runtime}", "--property", f"EnvironmentFile={env_file}",
        "--property", "MemoryMax=3072M", "--property", "Restart=on-failure",
        "--property", "RestartSec=2", "--property", "TimeoutStopSec=30",
        "/usr/bin/env", "-u", "NEXT_DIST_DIR", "HOSTNAME=127.0.0.1", f"PORT={BRIDGE}",
        f"APP_ROOT={runtime.parent if runtime.name == 'frontend' else runtime.parent.parent}", f"APP_USER={user}",
        node, "--max-old-space-size=2304", str(runtime / "server.js"))
    wait_until(lambda: healthy(BRIDGE, old_sha), 45, "Old frontend bridge failed readiness")
    route(path, CANONICAL, BRIDGE)
    print(f"CREDX_FRONTEND_HANDOFF bridge_ready {old_sha}", flush=True)


def canonical(expected):
    if not STATE.exists():
        return
    state = load_state()
    path = Path(state["config"])
    if not healthy(CANONICAL, expected):
        raise RuntimeError("Canonical frontend is not verified; keeping bridge")
    config = path.read_text()
    replace_upstream(config, BRIDGE, CANONICAL)
    route(path, BRIDGE, CANONICAL)
    print(f"CREDX_FRONTEND_HANDOFF canonical_ready {expected}", flush=True)


def stop(expected):
    if not STATE.exists():
        return
    state = load_state()
    path = Path(state["config"])
    # On pre-switch failure the original config remains canonical. On a
    # rollback it can also have been restored by the existing transaction.
    replace_upstream(path.read_text(), CANONICAL, BRIDGE)
    if not healthy(CANONICAL, expected):
        raise RuntimeError("Canonical frontend not verified; keeping bridge")
    # Reload and drain even if the on-disk file is canonical: a failed prior
    # reload may have left old workers pointing to the bridge.
    previous = workers()
    run("nginx", "-t")
    run("systemctl", "reload", "nginx")
    drain(previous)
    # A failed systemd-run may never have created the transient unit.
    unit_state = subprocess.run(["systemctl", "show", UNIT, "-p", "LoadState", "--value"],
                                capture_output=True, text=True)
    if unit_state.stdout.strip() != "not-found":
        if unit_state.returncode:
            raise RuntimeError("Cannot verify bridge unit state")
        run("systemctl", "stop", UNIT)
    if run("ss", "-H", "-ltn", f"sport = :{BRIDGE}"):
        raise RuntimeError("Bridge listener still active; retaining handoff receipt")
    (STATE / "receipt.json").unlink()
    STATE.rmdir()
    print("CREDX_FRONTEND_HANDOFF bridge_drained", flush=True)


def revert():
    """Move live traffic back before restarting the canonical rollback slot."""
    if not STATE.exists():
        raise RuntimeError("Frontend handoff state missing during rollback")
    state = load_state()
    path = Path(state["config"])
    if not healthy(BRIDGE, state["sha"]):
        raise RuntimeError("Rollback bridge not verified; cannot safely switch")
    match = UPSTREAM.search(path.read_text())
    if not match:
        raise RuntimeError("Unexpected rollback upstream")
    if match.group(2) == str(CANONICAL):
        route(path, CANONICAL, BRIDGE)
    else:
        replace_upstream(path.read_text(), BRIDGE, CANONICAL)


def restore():
    if not STATE.exists():
        return
    state = load_state()
    path = Path(state["config"])
    if not healthy(CANONICAL, state["sha"]):
        raise RuntimeError("Rollback frontend not verified; bridge retained")
    match = UPSTREAM.search(path.read_text())
    if not match:
        raise RuntimeError("Unexpected rollback upstream")
    if match.group(2) == str(BRIDGE):
        route(path, BRIDGE, CANONICAL)
    stop(state["sha"])


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("idle")
    sub.add_parser("restore")
    sub.add_parser("revert")
    p = sub.add_parser("start")
    p.add_argument("config", type=Path)
    p.add_argument("runtime", type=Path)
    p.add_argument("user")
    p.add_argument("env_file", type=Path)
    for action in ("canonical", "stop"):
        p = sub.add_parser(action)
        p.add_argument("sha")
    args = parser.parse_args()
    if args.action == "start":
        start(args.config, args.runtime, args.user, args.env_file)
    elif args.action in ("idle", "restore", "revert"):
        {"idle": idle, "restore": restore, "revert": revert}[args.action]()
    else:
        {"canonical": canonical, "stop": stop}[args.action](args.sha)


if __name__ == "__main__":
    main()
