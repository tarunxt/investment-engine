# Approved one-time private protective mail test

Acceptance frozen before edits: [25 Dec follow-up](https://github.com/tarunxt/investment-engine/pull/1950#issuecomment-8057101740).
Distinct receipt, not a risk event. The request cannot accept a destination,
stock, price, risk instruction or arbitrary message. Only exact active verified
owner and existing configured private mailbox, with a qualified configured
SMTP sender. No enabling live protective mail/monitor flags or scheduler.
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
