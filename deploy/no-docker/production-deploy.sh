#!/usr/bin/env bash

set -euo pipefail
deploy_started_at="$(date +%s)"
APP_ROOT="${APP_ROOT:-/srv/investment-engine}"
LEGACY_APP_ROOT="/srv/investor"
APP_USER="${APP_USER:-investment-engine}"
LEGACY_APP_USER="investor"
BACKEND_ENV_FILE="/etc/investor/backend.env"
FRONTEND_ENV_FILE="/etc/investor/frontend.env"
DEPLOY_LOCK_FILE="/run/investor-production-deploy.lock"
remote_artifact=""
contained_driver=""
rollback_armed=false
bridge_armed=false
original_scope="$DEPLOY_SCOPE"
export CREDX_RECOVERY_ROLLBACK_OWNER=workflow

cleanup_remote_artifact() {
  if [[ -n "${REMOTE_ARTIFACT_DIR:-}" && "$REMOTE_ARTIFACT_DIR" == /tmp/investor-deploy-* ]]; then
    rm -rf -- "$REMOTE_ARTIFACT_DIR"
  fi
}
finish_deployment() {
  status=$?
  rollback_failed=false
  trap - EXIT
  if [[ "$rollback_armed" == true ]]; then
    echo 'Contained promotion failed; restoring the complete previous backend artifact.' >&2
    if [[ "$bridge_armed" == true ]]; then
      # Keep the already-ready prior API serving through restoration. If the
      # handoff fails, still restore the canonical process; record the failure.
      sudo python3 "$contained_driver/recovery-gateway.py" bridge || status=1
    fi
    APP_ROOT="$APP_ROOT" APP_USER="$APP_USER" BACKEND_ENV_FILE="$BACKEND_ENV_FILE" \
      bash "$contained_driver/deploy-recovery.sh" --restore || { status=1; rollback_failed=true; }
  fi
  if [[ "$bridge_armed" == true && "$rollback_failed" == false ]]; then
    if sudo python3 "$contained_driver/recovery-gateway.py" canonical &&
      sudo python3 "$contained_driver/recovery-gateway.py" stop --root "$APP_ROOT"; then
      bridge_armed=false
    else
      status=1
      rollback_failed=true
      echo 'GATEWAY_ROLLBACK_BLOCKED: ready bridge retained for recovery.' >&2
    fi
  fi
  cleanup_remote_artifact
  if [[ "$rollback_failed" == true ]]; then
    echo "ROLLBACK_BLOCKED: stable recovery driver retained at $contained_driver" >&2
  elif [[ -n "$contained_driver" && "$contained_driver" == /tmp/investor-contained-driver.* ]]; then
    rm -rf -- "$contained_driver"
  fi
  exit "$status"
}
trap finish_deployment EXIT

command -v flock >/dev/null
sudo touch "$DEPLOY_LOCK_FILE"
sudo chown "$(id -u):$(id -g)" "$DEPLOY_LOCK_FILE"
exec 9>"$DEPLOY_LOCK_FILE"
echo "==> Waiting for the production host deployment lock"
if ! flock -w 1800 9; then
  echo "Timed out waiting for the production host deployment lock." >&2
  exit 1
fi

if [[ ! -d "$APP_ROOT" && -d "$LEGACY_APP_ROOT" ]]; then
  APP_ROOT="$LEGACY_APP_ROOT"
fi
if ! id "$APP_USER" >/dev/null 2>&1 && id "$LEGACY_APP_USER" >/dev/null 2>&1; then
  APP_USER="$LEGACY_APP_USER"
fi

echo "==> Production app root: $APP_ROOT"
echo "==> Production app user: $APP_USER"
echo "==> Resolved deployment scope: $DEPLOY_SCOPE"
command -v git >/dev/null
sudo test -d "$APP_ROOT/.git"
id "$APP_USER" >/dev/null

if [[ "$DEPLOY_SCOPE" != frontend-only ]]; then
  sudo -u root python3 - "$BACKEND_ENV_FILE" "${UPSTOX_LTP_ALLOWED_USERNAMES:-tarunxtcrypto}" <<'PY'
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

path = Path(sys.argv[1])
usernames = sys.argv[2]
if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:,[A-Za-z0-9_.-]+)*", usernames):
    raise SystemExit("Invalid UPSTOX_LTP_ALLOWED_USERNAMES deployment value")
existing = path.read_text().splitlines()
setting = re.compile(r"^\s*UPSTOX_LTP_ALLOWED_USERNAMES\s*=")
kept = [line for line in existing if not setting.match(line)]
source_stat = path.stat()
temporary = None
try:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     prefix=".backend.env.", delete=False) as output:
        temporary = Path(output.name)
        output.write("\n".join([*kept, f"UPSTOX_LTP_ALLOWED_USERNAMES={usernames}"]) + "\n")
        output.flush()
        os.fsync(output.fileno())
    os.chmod(temporary, stat.S_IMODE(source_stat.st_mode))
    os.chown(temporary, source_stat.st_uid, source_stat.st_gid)
    os.replace(temporary, path)
finally:
    if temporary is not None and temporary.exists():
        temporary.unlink()
PY
fi

case "$DEPLOY_SCOPE" in
  frontend-only)
    MIN_FREE_KB=1048576
    ;;
  backend-only)
    MIN_FREE_KB=1048576
    ;;
  full-stack)
    MIN_FREE_KB=2097152
    ;;
  *)
    echo "Invalid resolved deployment scope: $DEPLOY_SCOPE" >&2
    exit 1
    ;;
esac

AVAILABLE_KB="$(df -Pk "$APP_ROOT" | awk 'NR == 2 {print $4}')"
# Deployment never reclaims space by deleting diagnostics, audit
# records, source caches or rollback artifacts. Capacity recovery
# requires a separately reviewed operational action.
if (( AVAILABLE_KB < MIN_FREE_KB )); then
  echo "STORAGE_BLOCKED: deployment requires ${MIN_FREE_KB} KiB free; ${AVAILABLE_KB} KiB available. No files or logs were deleted." >&2
  exit 1
fi

source_sync_started_at="$(date +%s)"
sudo -u "$APP_USER" -H git -C "$APP_ROOT" diff --cached --quiet
sudo -u "$APP_USER" -H git -C "$APP_ROOT" fetch origin main
sudo -u "$APP_USER" -H git -C "$APP_ROOT" cat-file -e "${DEPLOY_COMMIT_SHA}^{commit}"
# Collect a fixed, read-only host-capacity receipt before any backend stop.
# The reviewed script is fetched from the exact release commit, not user input.
if ! sudo -u "$APP_USER" -H git -C "$APP_ROOT" show "$DEPLOY_COMMIT_SHA:deploy/no-docker/host-capacity-report.py" |
  sudo python3 - capture "$APP_ROOT"; then
  echo 'CREDX_HOST_CAPACITY null'
fi
if [[ "$DEPLOY_SCOPE" == frontend-only ]]; then
  # Proof is bound to the runner's exact immutable diff. Reject host
  # source drift before checkout; no backend driver runs on this path.
  [[ "$FRONTEND_BASE_SHA" =~ ^[0-9a-f]{40}$ ]]
  sudo -u "$APP_USER" -H git -C "$APP_ROOT" diff --quiet
  current_sha="$(sudo -u "$APP_USER" -H git -C "$APP_ROOT" rev-parse HEAD)"
  [[ "$current_sha" == "$FRONTEND_BASE_SHA" || "$current_sha" == "$DEPLOY_COMMIT_SHA" ]]
else
  # Driver and rollback handler survive checkout and source restoration.
  contained_driver=$(mktemp -d /tmp/investor-contained-driver.XXXXXX)
  chmod 0755 "$contained_driver"
  for driver_file in deploy-recovery.sh backend-recovery-artifact.py recovery-gateway.py; do
    sudo -u "$APP_USER" git -C "$APP_ROOT" show "$DEPLOY_COMMIT_SHA:deploy/no-docker/$driver_file" > "$contained_driver/$driver_file"
    chmod 0644 "$contained_driver/$driver_file"
  done
  sudo -u "$APP_USER" git -C "$APP_ROOT" show "$DEPLOY_COMMIT_SHA:backend/app/core/jwt_configuration.py" > "$contained_driver/jwt_configuration.py"
  chmod 0644 "$contained_driver/jwt_configuration.py"
  restored_source_sha=""
  if ! sudo -u "$APP_USER" -H git -C "$APP_ROOT" diff --quiet; then
    restored_source_sha=$(sudo -u "$APP_USER" python3 "$contained_driver/backend-recovery-artifact.py" verify-restored "$APP_ROOT")
    [[ "$restored_source_sha" =~ ^[0-9a-f]{40}$ ]]
    echo "==> Verified checked-out sources after production rollback"
  fi
  APP_ROOT="$APP_ROOT" APP_USER="$APP_USER" BACKEND_ENV_FILE="$BACKEND_ENV_FILE" \
    bash "$contained_driver/deploy-recovery.sh" --preflight
  # A previously blocked rollback can leave the old read bridge serving even
  # after the canonical backend eventually recovers. Resume only the proven
  # restored source view, under this same deployment lock, before creating a
  # new snapshot. Never overwrite or stop an unverified serving bridge.
  if sudo test -e "$APP_ROOT/.credx-deploy-read-bridge" ||
     sudo test -L "$APP_ROOT/.credx-deploy-read-bridge" ||
     sudo systemctl is-active --quiet investor-deploy-read-bridge.service; then
    [[ "$restored_source_sha" =~ ^[a-f0-9]{40}$ ]] || {
      echo 'RECOVERY_BRIDGE_BLOCKED: restored source proof unavailable.' >&2; exit 1;
    }
    sudo python3 "$contained_driver/recovery-gateway.py" recover-check \
      --root "$APP_ROOT" --expected-sha "$restored_source_sha"
    APP_ROOT="$APP_ROOT" APP_USER="$APP_USER" BACKEND_ENV_FILE="$BACKEND_ENV_FILE" \
      bash "$contained_driver/deploy-recovery.sh" --recheck-restored
    sudo python3 "$contained_driver/recovery-gateway.py" recover-finish \
      --root "$APP_ROOT" --expected-sha "$restored_source_sha"
  fi
  export CREDX_RECOVERY_ROLLBACK_DIR="$APP_ROOT/.recovery-release-${DEPLOY_COMMIT_SHA:0:12}-$(date +%s)-$$"
  APP_ROOT="$APP_ROOT" APP_USER="$APP_USER" BACKEND_ENV_FILE="$BACKEND_ENV_FILE" \
    CREDX_RECOVERY_RESTORED_SHA="$restored_source_sha" \
    bash "$contained_driver/deploy-recovery.sh" --prepare
  if sudo test -f /etc/nginx/conf.d/credx-recovery-gateway.conf &&
    [[ -f "$APP_ROOT/backend/app/core/deployment_bridge.py" ]]; then
    # The existing reviewed artifact is staged without touching live source.
    # The driver validates capacity, the active gateway, auth and connection
    # drain before this transaction is permitted to stop canonical services.
    sudo python3 "$contained_driver/recovery-gateway.py" start \
      --root "$APP_ROOT" --user "$APP_USER" --archive "$CREDX_RECOVERY_ROLLBACK_DIR/backend-source.tar.gz" \
      --backend-env "$BACKEND_ENV_FILE"
    bridge_armed=true
  elif [[ "$original_scope" == full-stack ]]; then
    echo 'Gateway bootstrap: one initial canonical restart is required.'
  elif sudo test -f /etc/nginx/conf.d/credx-recovery-gateway.conf; then
    echo 'Gateway bootstrap incomplete: full-stack recovery required.' >&2
    exit 1
  fi
  rollback_armed=true
  sudo systemctl stop investor-backend investor-recovery-analysis
fi
sudo -u "$APP_USER" -H git -C "$APP_ROOT" reset --hard "$DEPLOY_COMMIT_SHA"
actual_sha="$(sudo -u "$APP_USER" -H git -C "$APP_ROOT" rev-parse HEAD)"
if [[ "$actual_sha" != "$DEPLOY_COMMIT_SHA" ]]; then
  echo "EC2 checkout mismatch: expected=$DEPLOY_COMMIT_SHA actual=$actual_sha" >&2
  exit 1
fi
echo "==> Exact source sync: $(( $(date +%s) - source_sync_started_at ))s"

if [[ "$DEPLOY_SCOPE" != "backend-only" ]]; then
  remote_artifact="$REMOTE_ARTIFACT_DIR/$REMOTE_ARTIFACT_FILE"
  test -f "$remote_artifact"
  test -f "$remote_artifact.sha256"
  chmod 0755 "$REMOTE_ARTIFACT_DIR"
  chmod 0644 "$remote_artifact" "$remote_artifact.sha256"
fi

RECOVERY_DEPLOY=true
if [[ "$DEPLOY_SCOPE" != frontend-only ]]; then
  APP_ROOT="$APP_ROOT" APP_USER="$APP_USER" BACKEND_ENV_FILE="$BACKEND_ENV_FILE" \
    bash "$contained_driver/deploy-recovery.sh"
  if [[ "$bridge_armed" == true ]]; then
    sudo python3 "$contained_driver/recovery-gateway.py" canonical
  fi
  if [[ "$original_scope" == full-stack ]]; then
    sudo python3 "$contained_driver/recovery-gateway.py" bootstrap
    export CREDX_RECOVERY_GATEWAY_REQUIRED=1
  fi
fi
if [[ "$DEPLOY_SCOPE" == full-stack ]]; then DEPLOY_SCOPE=frontend-only; fi
if [[ "$DEPLOY_SCOPE" == frontend-only ]]; then
SKIP_GIT_SYNC=true \
APP_ROOT="$APP_ROOT" \
APP_USER="$APP_USER" \
BACKEND_ENV_FILE="$BACKEND_ENV_FILE" \
CREDX_CONTAINED_RELEASE_DRIVER="${contained_driver:+$contained_driver/deploy-recovery.sh}" \
FRONTEND_ARTIFACT="$remote_artifact" \
EXPECTED_FRONTEND_SHA="$DEPLOY_COMMIT_SHA" \
  bash "$APP_ROOT/deploy/no-docker/redeploy.sh" "$DEPLOY_SCOPE"
fi

if [[ "$DEPLOY_SCOPE" == backend-only ]]; then
  APP_ROOT="$APP_ROOT" APP_USER="$APP_USER" BACKEND_ENV_FILE="$BACKEND_ENV_FILE" \
    bash "$contained_driver/deploy-recovery.sh" --post-frontend-check
fi
if [[ "$bridge_armed" == true ]]; then
  sudo python3 "$contained_driver/recovery-gateway.py" verify
  sudo python3 "$contained_driver/recovery-gateway.py" stop --root "$APP_ROOT"
  bridge_armed=false
fi
rollback_armed=false

echo "==> EC2 deployment total: $(( $(date +%s) - deploy_started_at ))s"

