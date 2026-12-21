"""Transactional loopback gateway for the contained production API only.

The canonical backend remains on 8000. A short-lived, read-serving copy of
the previous exact backend artefact binds 8001 during source promotion.
The frontend and managed API vhost reach 8010; no public port is added.
This driver must run under the existing exclusive production deploy lock.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import tempfile
import time

GATEWAY = Path("/etc/nginx/conf.d/credx-recovery-gateway.conf")
ENV = Path("/etc/investor/credx-recovery-gateway.env")
DROPIN = Path("/etc/systemd/system/investor-frontend.service.d/90-credx-recovery-gateway.conf")
UNIT = "investor-deploy-read-bridge.service"
PORTS = {"canonical": 8000, "bridge": 8001}
GATEWAY_URL = "http://127.0.0.1:8010"
MARKER = "# Managed by Cred-X contained deployment gateway v1\n"
ENV_CONTENT = "BACKEND_API_URL=" + GATEWAY_URL + "\n"
DROPIN_CONTENT = "[Service]\nEnvironmentFile=" + str(ENV) + "\n"
AUTH_PATHS = ("/zerodha/status", "/zerodha/portfolio", "/runs/scorecards/india/revisions",
              "/runs/scorecards/indmoney_us/revisions")


def render(slot):
    port = PORTS[slot]
    return MARKER + f"""server {{
    listen 127.0.0.1:8010;
    server_name _;
    client_max_body_size 25m;
    location / {{
        proxy_pass http://127.0.0.1:{port};
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-For $http_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $http_x_forwarded_proto;
        proxy_connect_timeout 2s;
        proxy_read_timeout 600s;
        proxy_send_timeout 600s;
        proxy_next_upstream off;
        add_header X-CredX-Gateway-Slot {slot} always;
    }}
}}
"""


def command(*args, timeout=15, check=True):
    # No command output is printed: nginx -T, systemctl or a failing subprocess
    # can contain private configuration. Fixed exception descriptions only.
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"{args[0]} timed out or was unavailable") from None
    if check and result.returncode:
        raise RuntimeError(f"{args[0]} failed (status {result.returncode})")
    return result


def read_managed(path, allowed):
    if path.is_symlink():
        raise RuntimeError(f"Unexpected managed path type: {path.name}")
    if not path.exists():
        return None
    contents = path.read_text()
    if contents not in allowed:
        raise RuntimeError(f"Unexpected existing configuration: {path.name}")
    return contents


def replace(path, content):
    if path.is_symlink():
        raise RuntimeError("Refusing a linked managed configuration")
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    if content is None:
        path.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        tmp.chmod(0o644)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def probe(url, expected=200, slot=None):
    response = command("curl", "--noproxy", "*", "-sS", "--max-time", "4",
                       "-D", "-", "-o", "/dev/null", "-w", "\n%{http_code}", url,
                       timeout=5, check=False)
    if response.returncode or not response.stdout.rstrip().endswith("\n" + str(expected)):
        return False
    if slot:
        return bool(re.search(r"(?im)^X-CredX-Gateway-Slot:\s*" + re.escape(slot) + r"\s*$",
                              response.stdout))
    return True


def wait_for(url, slot=None, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if probe(url, slot=slot):
            return
        time.sleep(1)
    raise RuntimeError("Loopback readiness probe failed")


def switch(slot):
    old = read_managed(GATEWAY, [render(s) for s in PORTS])
    if old is None:
        raise RuntimeError("Gateway must be bootstrapped first")
    wait_for(f"http://127.0.0.1:{PORTS[slot]}/health/ready", seconds=20)
    if old == render(slot):
        wait_for(GATEWAY_URL + "/health/ready", slot, seconds=20)
        return
    try:
        replace(GATEWAY, render(slot))
        command("nginx", "-t")
        command("systemctl", "reload", "nginx")
        wait_for(GATEWAY_URL + "/health/ready", slot, seconds=20)
    except Exception:
        replace(GATEWAY, old)
        command("nginx", "-t")
        command("systemctl", "reload", "nginx")
        raise


def bootstrap():
    previous = {GATEWAY: read_managed(GATEWAY, [render("canonical")]),
                ENV: read_managed(ENV, [ENV_CONTENT]),
                DROPIN: read_managed(DROPIN, [DROPIN_CONTENT])}
    if all(value is not None for value in previous.values()):
        wait_for(GATEWAY_URL + "/health/ready", "canonical", seconds=20)
        return
    if any(value is not None for value in previous.values()):
        raise RuntimeError("Partial gateway configuration needs explicit repair")
    wait_for("http://127.0.0.1:8000/health/ready", seconds=20)
    try:
        for path, content in [(GATEWAY, render("canonical")), (ENV, ENV_CONTENT), (DROPIN, DROPIN_CONTENT)]:
            replace(path, content)
        command("nginx", "-t")
        command("systemctl", "daemon-reload")
        command("systemctl", "reload", "nginx")
        wait_for(GATEWAY_URL + "/health/ready", "canonical", seconds=20)
    except Exception:
        for path, value in previous.items():
            replace(path, value)
        command("nginx", "-t")
        command("systemctl", "daemon-reload")
        command("systemctl", "reload", "nginx")
        raise


def verify_topology():
    # Inspect only fixed fields, never print source configuration or env.
    if read_managed(GATEWAY, [render("canonical")]) is None:
        raise RuntimeError("Gateway not installed")
    if read_managed(ENV, [ENV_CONTENT]) is None or read_managed(DROPIN, [DROPIN_CONTENT]) is None:
        raise RuntimeError("Frontend gateway binding not installed")
    pid = command("systemctl", "show", "investor-frontend", "--property=MainPID", "--value").stdout.strip()
    if not re.fullmatch(r"[1-9][0-9]*", pid):
        raise RuntimeError("Frontend PID unavailable")
    env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    if env.count(ENV_CONTENT.strip().encode()) != 1:
        raise RuntimeError("Active frontend has not adopted gateway")
    raw = re.sub(r"(?m)#.*$", "", command("nginx", "-T").stdout)
    upstreams = re.findall(r"\bupstream\s+investor_backend\s*\{([^{}]*)\}", raw)
    endpoints = re.findall(r"\bserver\s+([^\s;]+)[^;]*;", "\n".join(upstreams))
    if endpoints != ["127.0.0.1:8010"]:
        raise RuntimeError("Active public API upstream has not adopted gateway")
    # The only direct proxy to 8000 must be the local gateway.
    if len(re.findall(r"\bproxy_pass\s+http://127\.0\.0\.1:8000(?:[/;\s])", raw)) != 1:
        raise RuntimeError("Unexpected direct backend proxy")
    wait_for(GATEWAY_URL + "/health/ready", "canonical", seconds=20)
    if not probe("http://127.0.0.1:3000/backend-api/health/live"):
        raise RuntimeError("Frontend backend-proxy readiness unavailable")


def check_capacity(root):
    values = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        if match := re.fullmatch(r"(MemTotal|MemAvailable):\s+([0-9]+)\s+kB", line):
            values[match[1]] = int(match[2])
    if (values.get("MemAvailable", 0) < 3 * 1024**2 or
            shutil.disk_usage(root).free < 2 * 1024**3 or
            (os.cpu_count() or 0) < 2 or os.getloadavg()[0] > 1.5):
        raise RuntimeError("Capacity guard blocked overlapping backend processes")


def drain(port, seconds=45):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        connections = command("ss", "-Htn", "state", "established",
                              f"( sport = :{port} )").stdout
        if not connections.strip():
            time.sleep(2)
            if not command("ss", "-Htn", "state", "established",
                           f"( sport = :{port} )").stdout.strip():
                return
        time.sleep(1)
    raise RuntimeError("Backend connections did not drain; safe promotion blocked")


def bridge_root(root):
    return root / ".credx-deploy-read-bridge"


def start(root, user, archive, backend_env):
    verify_topology()
    check_capacity(root)
    path = bridge_root(root)
    if path.exists() or path.is_symlink():
        raise RuntimeError("Previous deployment bridge retained; refusing to replace it")
    if command("systemctl", "is-active", "--quiet", UNIT, check=False).returncode == 0:
        raise RuntimeError("Deployment bridge already active")
    # Refuse archive drift before any temporary service starts. The archive
    # is the existing rollback proof, not an uploaded or arbitrary path.
    manifest = json.loads((archive.parent / "manifest.json").read_text())
    with archive.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if manifest.get("archive_sha256") != digest:
        raise RuntimeError("Previous release artifact digest mismatch")
    with tarfile.open(archive, "r:gz") as source:
        for member in source.getmembers():
            name = Path(member.name)
            if not member.isfile() or name.is_absolute() or ".." in name.parts:
                raise RuntimeError("Unsafe previous release artifact member")
    owner = pwd.getpwnam(user)
    path.mkdir(mode=0o700)
    os.chown(path, owner.pw_uid, owner.pw_gid)
    try:
        # The private, hashed previous-release artifact was constructed by the
        # existing tracked-source snapshot driver before source replacement.
        command("sudo", "-u", user, "tar", "-xzf", str(archive), "-C", str(path), timeout=60)
        if not (path / "backend/app/core/deployment_bridge.py").is_file():
            raise RuntimeError("Previous release lacks the scheduler-isolation contract")
        command("systemd-run", "--unit=" + UNIT, "--collect", "--quiet",
                "--property=User=" + user, "--property=Group=" + user,
                "--property=WorkingDirectory=" + str(path / "backend"),
                "--property=EnvironmentFile=" + str(backend_env),
                "--property=MemoryMax=1024M", "--property=CPUWeight=100",
                "--property=TimeoutStopSec=20", "--property=Restart=no",
                "/usr/bin/env", "CREDX_RECOVERY_MODE=1", "CREDX_DEPLOYMENT_BRIDGE=1",
                "APP_ROOT=" + str(path), "PYTHONPATH=" + str(path / "backend"),
                "ZERODHA_RECOVERY_MANUAL_ORDERS_ENABLED=false", "PYTHONDONTWRITEBYTECODE=1",
                str(root / "backend/.venv/bin/python"), "-m", "uvicorn", "app.main:app",
                "--host", "127.0.0.1", "--port", "8001", "--workers", "1",
                "--timeout-keep-alive", "2", "--timeout-graceful-shutdown", "15", timeout=25)
        wait_for("http://127.0.0.1:8001/health/ready", seconds=75)
        pid = command("systemctl", "show", UNIT, "--property=MainPID", "--value").stdout.strip()
        if not re.fullmatch(r"[1-9][0-9]*", pid):
            raise RuntimeError("Bridge PID unavailable")
        flags = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        if not all(flags.count(value) == 1 for value in (
            b"CREDX_RECOVERY_MODE=1", b"CREDX_DEPLOYMENT_BRIDGE=1",
            b"ZERODHA_RECOVERY_MANUAL_ORDERS_ENABLED=false",
        )):
            raise RuntimeError("Bridge containment flags not confirmed")
        if not all(probe("http://127.0.0.1:8001" + p, expected=401) for p in AUTH_PATHS):
            raise RuntimeError("Bridge did not reach the existing authentication boundary")
        if not probe("http://127.0.0.1:8001/health/live"):
            raise RuntimeError("Bridge liveness unavailable")
        switch("bridge")
        drain(8000)
    except Exception:
        # Canonical has not stopped yet. If rerouting fails, keep the ready
        # bridge and artifact rather than taking down the current route.
        switch("canonical")
        stop(root)
        raise


def recover_retained(root):
    """Finish a previously blocked rollback, after the caller verifies source
    and recovery service mode under the same exclusive production lock."""
    path = bridge_root(root)
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError("Retained bridge artifact not confirmed")
    original = read_managed(GATEWAY, [render(s) for s in PORTS])
    if original is None:
        raise RuntimeError("Retained bridge gateway not installed")
    if command("systemctl", "is-active", "--quiet", UNIT, check=False).returncode != 0:
        raise RuntimeError("Retained bridge service not confirmed active")
    original_slot = "bridge" if original == render("bridge") else "canonical"
    wait_for(GATEWAY_URL + "/health/ready", original_slot, seconds=20)
    wait_for("http://127.0.0.1:8001/health/ready", seconds=20)
    wait_for("http://127.0.0.1:8000/health/ready", seconds=20)
    if not all(probe("http://127.0.0.1:8000" + p, expected=401) for p in AUTH_PATHS):
        raise RuntimeError("Restored canonical API did not reach authentication")
    if not probe("http://127.0.0.1:8000/health/live"):
        raise RuntimeError("Restored canonical liveness unavailable")
    switch("canonical")
    try:
        verify_topology()
        if not all(probe(GATEWAY_URL + p, expected=401, slot="canonical") for p in AUTH_PATHS):
            raise RuntimeError("Restored gateway did not reach canonical authentication")
    except Exception:
        # No bridge stop or artifact removal has occurred. Revert the route
        # only when the previous gateway was the confirmed serving bridge.
        if original_slot == "bridge":
            switch("bridge")
        raise
    # stop() requires canonical routing and drains prior connections before
    # stopping or deleting the dedicated temporary bridge copy.
    stop(root)


def stop(root):
    if read_managed(GATEWAY, [render("canonical")]) is None:
        raise RuntimeError("Cannot stop bridge until canonical gateway is restored")
    wait_for(GATEWAY_URL + "/health/ready", "canonical", seconds=20)
    path = bridge_root(root)
    active = command("systemctl", "is-active", "--quiet", UNIT, check=False).returncode
    if active == 0:
        drain(8001)
        command("systemctl", "stop", UNIT, timeout=30)
    elif active not in (3, 4):
        raise RuntimeError("Bridge service state could not be confirmed")
    if command("systemctl", "is-active", "--quiet", UNIT, check=False).returncode not in (3, 4):
        raise RuntimeError("Bridge process is not confirmed stopped")
    if path.is_symlink():
        raise RuntimeError("Bridge artifact is a symlink")
    if path.exists():
        # Only the dedicated temporary bridge copy is disposable; the previous
        # release rollback artifact and all audit evidence remain untouched.
        shutil.rmtree(path)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("operation", choices=["bootstrap", "verify", "start", "canonical", "bridge", "stop", "recover-retained"])
    p.add_argument("--root", type=Path)
    p.add_argument("--user")
    p.add_argument("--archive", type=Path)
    p.add_argument("--backend-env", type=Path)
    a = p.parse_args()
    try:
        # Actual production invocations are serialized by the parent script.
        if a.operation == "bootstrap":
            bootstrap()
        elif a.operation == "verify":
            verify_topology()
        elif a.operation == "start":
            start(a.root, a.user, a.archive, a.backend_env)
        elif a.operation == "stop":
            stop(a.root)
        elif a.operation == "recover-retained":
            recover_retained(a.root)
        else:
            switch(a.operation)
        print("CREDX_RECOVERY_GATEWAY " + a.operation + " ok", flush=True)
    except (RuntimeError, OSError, ValueError) as exc:
        # All RuntimeError messages above are fixed and contain no config or
        # credential values; other exceptions can contain sensitive paths.
        print("CREDX_RECOVERY_GATEWAY " + a.operation + " failed: " +
              (str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__), flush=True)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
