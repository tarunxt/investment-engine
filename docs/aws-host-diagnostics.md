# Cred-X: fixed read-only production host diagnostics

The existing production GitHub OIDC connection can run a per-instance
SSM release document and inspect failed invocations. It cannot inspect
live systemd services after a failing rollback using the current AWS
stack. Public health and a frontend fingerprint alone do not prove
canonical backend recovery.

## One-time activation (existing AWS stack, Mumbai)

1. An authorized AWS operator must review a change set for the existing
   release-transport CloudFormation stack, using the updated
   `deploy/no-docker/credx-ssm-deploy.yml` and the existing parameter values.
   The expected changes are creation of the parameterless
   `CredXReadHostDiagnostics` SSM document and an in-place update to the
   existing GitHub production role policy adding that document ARN. The
   allowed instance, OIDC identity, trust condition and existing release
   permissions remain unchanged. Reject unexpected changes or replacement
   of existing resources. Do not create an additional release stack.
2. Apply only that reviewed change set. No public ports, secrets, SSH
   keys, static credentials, general-purpose Run Command documents, or
   new billable hosts are required. GitHub minutes and SSM operations
   remain subject to existing account budgets.
3. Dispatch **Deploy to Production** on `main` with scope
   `diagnose-host`. Check that Detect deployment scope, Build production
   frontend artifact and Deploy jobs are skipped. Only the fixed
   read-only document should execute. Inspect the validated receipt,
   including its UTC observation time and any missing fields.
4. Only after this end-to-end test, set the non-secret GitHub repository
   variable `CREDX_HOST_DIAGNOSTICS_ENABLED` to `true`. Future failed
   production promotions will automatically run this same diagnostic.
   This is opt-in so existing installations do not fail merely because
   the new SSM document has not yet been activated.

## What the evidence means

- Canonical backend direct readiness (8000) is separate from its
  recovery bridge (8001); the gateway (8010) must report its observed
  slot as canonical or bridge. A public 200 from the bridge is not
  proof that canonical is ready.
- Fixed systemd properties for the backend, recovery analysis worker,
  frontend and both temporary bridge services are allowlisted.
  Recent service journals are categorized on the host, without emitting
  raw messages, environment variables or customer data. Categories
  are hints, not necessarily the cause of the latest failure.
- Frontend fingerprint (3000/3001) and checkout SHA are separately
  identified. A checkout SHA does not prove the active backend binary
  or restored source matches it.
- The collector is a point-in-time read; failures and unknown states
  remain visible. Its successful transport or canonical-path indicator
  is not release approval, artifact verification or proof of rollback.
  If rollback was blocked, verify canonical source/artifact, services,
  active routing and previous request drain before another promotion.
  Never stop a potentially serving bridge based on a public endpoint
  alone.

## Resuming a retained backend bridge

If a failed deployment retains the previous read bridge, a reviewed manual
full-stack release can recover the canonical route under the existing host
lock before taking its new snapshot. The driver requires the recorded, exact
restored Git source view (not simply the checkout SHA), the old frontend's
matching fingerprint and a live, contained bridge with the existing auth
boundary. It drains port 8000, restarts only the two isolated analysis consumers
from the verified source, checks direct readiness and authenticated boundary,
then restores and verifies the canonical route before draining/stopping the
bridge. It does not touch financial consumers, the database, user data or
the retained rollback archive. If any proof is unavailable, the release is
blocked; if canonical routing fails before cleanup, the serving bridge is
retained. A failed cleanup prevents another promotion. Never use this path
to recover a different or unverified source revision.

The SSM output transport preserves stdout exactly (including its existing
newline). The validator rejects extra lines, arbitrary text and stale
receipts; a line added by the transport must not invalidate an otherwise
valid receipt.

The AWS role must not permit callers to supply their own commands to this
document or add broad IAM, shell, network, secret or broker permissions.
The workflow validates structured output and rejects missing, unexpected
or stale data rather than printing raw SSM logs. Disable the opt-in
variable to stop automatic diagnostics; an authorized operator can
remove the added document and narrow role grant through a separately
reviewed change set without modifying the release transport.
