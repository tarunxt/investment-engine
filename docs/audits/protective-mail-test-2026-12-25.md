# Approved one-time private protective mail test

Acceptance frozen before edits: [25 Dec follow-up](https://github.com/tarunxt/investment-engine/pull/1950#issuecomment-8057101740).
Distinct receipt, not a risk event. The request cannot accept a destination,
stock, price, risk instruction or arbitrary message. Only exact unique active
verified owner and existing configured private mailbox, with a qualified
configured SMTP sender. If both protective-specific mailbox settings are absent,
the existing designated project-owner registration is used for this test only;
a partial or conflicting configuration fails closed. No enabling live
protective mail/monitor flags or scheduler.
Existing recovery allows only GET/HEAD on the exact shared test receipt and
POST during 25 Dec IST; POST automatically denied at midnight, also by the
route irrespective of containment mode. No changing network/egress rules.

One receipt per owner; commit enqueue independently, claim before transport,
use the same strict TLS SMTP transport and same retry/ambiguity bounds as
incident mail. Background is request-triggered only, not a new periodic paid
job. Repeated reads, concurrent POSTs and accepted/ambiguous outcomes cannot
cause duplicate submission. Explicit pre-send retry only within approval.
Persist actual status, attempt and timestamps; never equate SMTP acceptance
with inbox receipt. Check test Message-ID and recipient in the mailbox.
If owner, SMTP, network or delivery remains unavailable, report the exact
blocker rather than fabricate an incident or mail receipt. Existing order,
quote, paid-analysis and risk-event policy remains unchanged.

Test: protective runtime fixture verifies zero real protective events/outbox
rows, owner mismatch, durable enqueue, definite pre-send failure, due-only
retry, same Message-ID, terminal deduplication, expired approval; recovery
test rejects all extra path/method scopes and denies expired POST.

Additional owner-approved verification correction:
[scope](https://github.com/tarunxt/investment-engine/pull/1951#issuecomment-8057409979).
Existing accounts had remained unverified despite a valid Google sign-in.
Only after the existing cryptographic verification and unique active account
resolution, record verification and an activity entry in the same transaction
as normal sign-in. No manual flag updates, changed role, session/token logic,
or weakened authentication. Signed fixture tests invalid proof, inactive
account, successful repeat sign-in, durable verification and audit dedup.
Fresh genuine sign-in and /auth/me read-back are required before the live test.
