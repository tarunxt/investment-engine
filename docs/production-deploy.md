# Production deploy runbook

GitHub Actions deploys the reviewed commit from `main` through AWS Systems Manager Run Command in Mumbai. The deployment uses short-lived AWS credentials from GitHub OpenID Connect (OIDC).

## Production target

- Domain: `https://cred-x.in`
- EC2 app root: `/srv/investor`
- App user: `investor`
- Backend: FastAPI on `127.0.0.1:8000`
- Frontend: Next.js on `127.0.0.1:3000`
- Services restarted by deploy:
  - `investor-backend`
  - `investor-celery-worker` — dedicated `ai` Stage 3 execution and reconciliation
  - `investor-celery-email-worker` — dedicated low-priority `email`
  - `investor-celery-auto-live-worker` — dedicated `auto_live` planning queue
  - `investor-celery-beat`
  - `investor-celery-beat-worker` — `beat` periodic-dispatch queue
  - `investor-frontend` for full-stack deploys

## AWS and GitHub setup

An AWS administrator provisions `deploy/no-docker/credx-ssm-deploy.yml` in
`ap-south-1` using the existing EC2 instance ID and its IAM role name.
The instance must be online in Systems Manager with an agent that supports
`ENV_VAR` interpolation (3.3.2746.0 or newer) and have the AWS CLI installed.
The stack grants the existing instance role only the Systems Manager actions
needed for this connection and read access to the deployment files.

Create the GitHub environment `credx-production` with deployment branch
policy restricted to the `main` branch. Set its environment variables
`CREDX_DEPLOY_ROLE_ARN`, `CREDX_DEPLOY_INSTANCE_ID` and
`CREDX_DEPLOY_BUCKET` from the stack outputs. The IAM trust policy requires
this repository and this environment. The deployment role can call only the
two Cred-X command documents against the production instance.

Run the workflow on `main` with scope `verify` to test OIDC, the public
build flag lookup and an S3 write/read round trip. This scope does not
change the checkout or restart services. The workflow prints the Systems
Manager invocation ID. Full command output is available in the AWS account.

## Optional GitHub repository variables

The workflow first resolves `EC2_APP_PATH` / `EC2_APP_USER` when configured.
For compatibility with older hosts it otherwise tries
`/srv/investment-engine` / `investment-engine`, then falls back to the
canonical `/srv/investor` / `investor` layout. Direct use of
`deploy/no-docker/redeploy.sh` starts with the canonical layout and performs
the inverse fallback.

The CI frontend build also accepts these non-secret repository variables. The
defaults match the current Cred-X production configuration:

- `PROD_NEXT_PUBLIC_API_URL`: defaults to `https://api.cred-x.in`
- `PROD_NEXT_PUBLIC_FRONTEND_URL`: defaults to `https://cred-x.in`
- `PROD_NEXT_PUBLIC_BRAND_PREFIX`: defaults to `Cred-X`
- `PROD_NEXT_PUBLIC_BRAND_ACRONYM`: defaults to `TIE`
- `PROD_NEXT_PUBLIC_BRAND_EXPANSION`: defaults to
  `Tarun's Investment Engine`
- `PROD_NEXT_PUBLIC_DISABLE_AUTH`: defaults to `false`
- `PROD_NEXT_PUBLIC_DISABLE_API_PROXY`: defaults to `false`
- `PROD_NEXT_PUBLIC_API_DEBUG`: defaults to `false`
- `PROD_NEXTAUTH_URL`: defaults to `https://cred-x.in`

All `PROD_NEXT_PUBLIC_*` values must match their effective
`NEXT_PUBLIC_*` values in `/etc/investor/frontend.env`. The artifact records
these public values, and EC2 rejects a mismatch before promotion so client
bundles cannot silently drift from runtime configuration. Authentication
secrets remain exclusively in `/etc/investor/frontend.env` and are loaded by
systemd at runtime.

## How deploy works

The workflow `.github/workflows/deploy.yml` runs on every push to `main` and
can also be run manually from `main` with `auto`, `frontend`, `backend`, or
`full` scope. A push following a failed, cancelled, or unverifiable deploy is
forced to full-stack so a skipped deployment cannot leave backend migrations
or services behind. A manually requested narrow scope is also broadened to
full-stack unless the current `main` SHA already has a successful
deployment. `scripts/release-prod.sh --scope` adds a visible commit directive;
the workflow combines it with detected changes and never lets it mask a broader
required scope.

Pushes are classified as:

- `frontend-only`: every deployment-relevant change is under `frontend/`
- `backend-only`: every deployment-relevant change is under `backend/`
- `full-stack`: frontend and backend both changed, or a workflow, deployment
  script, shared script, environment template, or root deployment file changed
- `none`: documentation or other non-runtime files changed

For frontend and full-stack scopes, GitHub Actions:

1. Uses Node.js 22 on Ubuntu 22.04, restores the npm cache, and restores the
   reusable Webpack build cache.
2. Logs runner CPU, memory, swap, and disk diagnostics.
3. Runs `npm ci` and the forced-Webpack production build under
   `/usr/bin/time -v`.
4. Packages a self-contained Next.js standalone runtime with its traced
   dependencies, deduplicated `public` files, static assets, build fingerprint,
   and a non-secret deployment manifest. Tests, build caches, and development
   configuration files are excluded.
5. Uploads the checksummed artifact to the private deployment bucket. EC2 downloads it using its instance role. S3 expires the transfer files after two days.

EC2 syncs the exact commit that produced the artifact, not whichever commit is
newest when a queued deploy starts. The artifact is extracted directly into
the inactive `.next` / `.next-candidate` slot; the selected active slot is
never removed or overwritten during candidate preparation. EC2 validates the
source lockfile, Node major, platform, architecture, glibc compatibility,
public build configuration, and Webpack policy, then starts the candidate on
isolated ports to exercise its fingerprint, authentication boundary, login,
dashboard, Bullpen AI, route assets, and backend proxy before promotion. The
active pointer changes atomically only after those checks, and the old active
slot remains intact as the rollback target.
The production host must run Node.js 22; exact-major validation rejects an
artifact before promotion when the host runtime differs from the CI builder.
Slot selection accepts only the two exact active/inactive pairings, and the
candidate is validated again immediately before pointer promotion. A legacy
slot is rollback-capable only when its shared `next` executable is still
present; an internal standalone `.next` directory cannot be mistaken for a
legacy outer slot.

The launcher includes a fail-closed compatibility path for the initial
artifact migration state: when no active pointer exists and a manifest-backed
standalone runtime is present directly under `frontend/`, it can serve that
runtime while a candidate is prepared in the inactive slot. Once a pointer
exists, this root fallback is disabled so it cannot conceal a broken selected
release. Rollback can remove the newly created pointer and return to this
validated root runtime during that one-time migration.
Deployment CLIs canonicalize their direct-execution path before dispatching so
the production `/srv/investor` compatibility symlink cannot turn slot
selection, artifact validation, or pointer updates into silent no-ops.

After restarting `investor-frontend`, the deployment verifies service
stability, the exact runtime fingerprint, Auth.js routes, login, authenticated
dashboard and Bullpen redirect contracts, JavaScript and CSS assets, and the
same-origin backend proxy. Any failure restores and re-reads the old pointer,
restarts the previous frontend runtime, restores any changed service or Nginx
configuration, and finally re-verifies its stability, login, Auth.js payloads,
protected-route redirects, static assets, and backend proxy before reporting
rollback success.
Frontend-only deployments never install Python packages, run Alembic, install
backend systemd templates, or restart backend/Celery services. Nginx reloads
only when its rendered configuration actually changes.

Backend-only and the backend half of full-stack deploys retain the existing
dependency installation, migration, service restart, and live/ready health
checks. Each CI and EC2 phase prints a timing summary. The PR workflow performs
isolated Webpack and Turbopack cold-build/runtime benchmarks; Webpack remains
the production artifact until Turbopack has repeatable compatibility evidence.
Deploy workflows retain their GitHub concurrency guard. Disk recovery has its
own queue so it cannot evict a pending real deployment, while both paths take
the same host-level lock before changing the EC2 checkout or services.

## Celery topology and Auto-Live recovery

Production deliberately isolates Auto-Live planning from long-lived Stage 3
remote-order reconciliation:

| Queue | Consumer | Work |
| --- | --- | --- |
| `auto_live` | `investor-celery-auto-live-worker` | `execute_polymarket_auto_live_run` (Stage 1/2 planning and the run handoff) |
| `ai` | `investor-celery-worker` | Stage 3 intent execution/reconciliation, audit-refresh work, and ordinary AI work |
| `email` | `investor-celery-email-worker` | low-priority email delivery |
| `beat` | `investor-celery-beat-worker` | periodic Auto-Live dispatch, reconciliation, watchdog, and outbox tasks |

Legacy `/etc/investor/backend.env` files may retain
`CELERY_WORKER_QUEUES=ai,email`; the canonical primary launcher deliberately
consumes only `ai`, and the email unit consumes only `email`. The two workers
default to one child each, preserving the former total primary concurrency of
two. Keep prefetch at one. The dedicated planning worker also defaults to
concurrency `1` and prefetch `1`.
Do not merge `auto_live` back into `ai` (or leave `beat` on the primary worker)
to increase throughput: that would allow slow remote-order reconciliation or
periodic work to reserve planning capacity again.

The canonical primary launcher defaults to concurrency `1`, replaces a child
after 25 tasks or after it retains 800,000 KiB, and the planning worker replaces
its only child after every completed run. The email worker supplies the second
existing child on a separate low-priority queue and uses a 400,000 KiB memory
bound. Bullpen runtime calls are serialized by the shared runtime broker, so
extra AI prefork children do not increase remote-order throughput. The deploy removes the obsolete
`/etc/systemd/system/investor-celery-worker.service.d/no-beat-queue.conf`
drop-in and refuses to continue if any remaining override bypasses
`deploy/no-docker/scripts/run-celery-worker.sh`.

The live Bullpen dashboard reads the additive
`console_projection` beside the newest run; it never selects the full TOAST run
payload. The legacy `/polymarket/auto-live/summary` endpoint still returns ten
full run snapshots for compatible clients. History uses the paginated
`/polymarket/auto-live/history` projection and full detail remains lazy.

The run record exposes a durable task lifecycle: `QUEUED` means waiting for the
Auto-Live worker, `RESERVED` means received but waiting for a pool slot, and
`STARTED` has a worker heartbeat. Recovery never treats an ambiguous Celery
`PENDING` result, a partial inspect response, or an unchanged workflow timestamp
as proof that a queued/reserved task died. A started task is only marked
worker-lost after heartbeat expiry, the configured grace period, complete negative
worker evidence, and no redelivery; the two-hour workflow circuit breaker remains
the absolute limit. Deploy startup recovery is delayed so late-acknowledged work
has an opportunity to redeliver before any destructive action.

Redis remains the fast queue and lease store, but production Redis must use
`maxmemory-policy noeviction`: an evicted lease should never be normal operating
behavior. PostgreSQL session advisory fences backstop both a planning run and a
Stage 3 intent while remote work is in flight, so an unexpected Redis eviction
cannot admit concurrent work. Confirm the Redis policy before enabling live work:

```bash
sudo -u investor -H bash -lc '
  set -a; source /etc/investor/backend.env; set +a
  redis-cli -u "$REDIS_URL" CONFIG GET maxmemory-policy
'
```

If it is not `noeviction`, set `maxmemory-policy noeviction` in the host Redis
configuration, restart Redis during a planned maintenance window, and verify the
command again. Do not use an LRU/LFU/TTL eviction policy for this deployment.

After a deploy that adds this topology, verify all four backend task services:

```bash
sudo systemctl status \
  investor-celery-worker \
  investor-celery-auto-live-worker \
  investor-celery-beat \
  investor-celery-beat-worker --no-pager
sudo journalctl -u investor-celery-auto-live-worker -n 100 --no-pager
```

On older hosts, the deploy script resolves the equivalent
`investment-engine-*` service names. Do not manually stop or purge an
`auto_live` queue during a rolling restart: the run execution lease and
late-acknowledgement/redelivery handling are what preserve exactly-once planning.

### Auto-Live queue and lease verification

Run these from the production host after sourcing `/etc/investor/backend.env`.
They are read-only diagnostics; replace `RUN_ID` and `INTENT_ID` with the
values under investigation.

```bash
sudo -u investor -H bash -lc '
  cd /srv/investor/backend
  set -a; source /etc/investor/backend.env; set +a
  .venv/bin/celery -A app.infrastructure.messaging.celery_app inspect active_queues
  .venv/bin/celery -A app.infrastructure.messaging.celery_app inspect active
  .venv/bin/celery -A app.infrastructure.messaging.celery_app inspect reserved
  .venv/bin/celery -A app.infrastructure.messaging.celery_app inspect scheduled
'
```

```bash
sudo -u investor -H bash -lc '
  set -a; source /etc/investor/backend.env; set +a
  for queue in ai auto_live beat email; do
    printf "%s=" "$queue"
    redis-cli -u "$CELERY_BROKER_URL" LLEN "$queue"
  done
'
```

```bash
sudo -u investor -H env RUN_ID='replace-run-id' bash -lc '
  cd /srv/investor/backend
  set -a; source /etc/investor/backend.env; set +a
  .venv/bin/python - <<"PY"
import os
from app.domains.polymarket_auto_live.repository import SyncPolymarketAutoLiveRepository
from app.domains.polymarket_auto_live.run_lifecycle import (
    get_auto_live_run_execution_lease_sync,
)
from app.domains.polymarket_auto_live.advisory_lock import (
    auto_live_run_execution_advisory_lock_is_live_sync,
)
from app.infrastructure.database.sync_session import SyncSessionLocal

run_id = os.environ["RUN_ID"]
with SyncSessionLocal() as session:
    run = SyncPolymarketAutoLiveRepository(session).get_run(run_id)
print(run.task_lifecycle.model_dump(mode="json") if run and run.task_lifecycle else None)
print(get_auto_live_run_execution_lease_sync(run_id))
print({"run_advisory_fence_live": auto_live_run_execution_advisory_lock_is_live_sync(run_id)})
PY
'
```

```bash
sudo -u investor -H env INTENT_ID='replace-intent-id' RUN_ID='replace-run-id' bash -lc '
  cd /srv/investor/backend
  set -a; source /etc/investor/backend.env; set +a
  .venv/bin/python - <<"PY"
import os
from app.domains.polymarket_auto_live.order_intent_lease import (
    get_order_intent_operation_lease_sync,
)
from app.domains.bullpen_run_audit.tasks import _audit_refresh_key, _audit_refresh_redis_client

intent_id = os.environ["INTENT_ID"]
run_id = os.environ["RUN_ID"]
print(get_order_intent_operation_lease_sync(intent_id))
client = _audit_refresh_redis_client()
try:
    print({
        "audit_refresh_pending": client.get(_audit_refresh_key("pending", run_id)),
        "audit_refresh_lease": client.get(_audit_refresh_key("lease", run_id)),
    })
finally:
    client.close()
PY
'
```

To spot a duplicate broker fan-out, inspect `active`, `reserved`, and
`scheduled` above and ensure each
`reconcile_auto_live_order_intent` appears at most once per intent ID. The
worker logs should remain free of the former materialization collision:

```bash
sudo journalctl -u investor-celery-worker --since '1 hour ago' --no-pager \
  | rg 'duplicate key.*snapshot_id.*event_key|Stage 3 order-intent audit refresh failed'
```

## Manual deploy

From GitHub Actions, run **Deploy to Production** manually:

- `frontend`: frontend artifact and frontend/proxy verification only
- `backend`: backend-only deploy
- `full`: backend + frontend deploy
- `auto`: full deploy when run manually

## Important rule

Do not manually edit production files on EC2 as the normal path. Those edits can be overwritten by the next deploy. Make the change in GitHub, merge/push to `main`, and let the deploy workflow update EC2.

## Manual Zerodha orders during recovery

The operator-approved `ZERODHA_RECOVERY_MANUAL_ORDERS_ENABLED` setting defaults
to true. Set it to false to restore the previous complete order block. Recovery
mode itself stays enabled. Only the two authenticated protected-market order
endpoints and the read-only Zerodha order book are added to its HTTP allowlist.
The existing direct-market enable flag and Kite credentials are still required.

Only those protected handlers enter the manual order scope, after authentication
and token lookup. The transport exception permits regular MARKET orders with
market protection, CNC product, and NSE/BSE exchange. Generic orders, mutations
outside that scope, Polymarket, trading task publication, and all legacy trading
workers/schedulers remain blocked. Deployment continues to verify those services
are stopped and that the recovery queue is isolated. No pending order is replayed.

Protected-order requests use a 180-second BFF deadline, 190-second browser
deadline, and 200-second public proxy deadline; they are never retried on timeout.
A missing response is not evidence of a missing order: inspect Kite before retrying.
