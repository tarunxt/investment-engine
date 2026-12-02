# Rebalance release replay

Use the same frozen inputs to compare a baseline and one named candidate for
India and US. The evaluation command reads local JSON and prints a report. It
does not fetch market data, spend provider credits, alter workflow snapshots,
or submit orders.

```sh
cd backend
python scripts/replay_rebalance.py frozen-evidence.json --digest
python scripts/replay_rebalance.py comparison-input.json > comparison-report.json
```

The parser rejects duplicate members and invalid inputs before writing output to
stdout. Redirect to a new filename and inspect the result before placing a
reviewed report on the server. A cohort's `passed` field reflects this replay
only. An operator must verify the source artifacts and enable the matching
server-managed cohort explicitly.

For a live comparison with existing terminal incumbent and candidate records,
export one matched frozen revision from a read-only
database connection. The same command accepts `--portfolio indmoney_us` for
the US market. Run it in the authorized operations environment. Pair exports
include the frozen portfolio context and must be kept in restricted storage.

To collect a candidate before promotion, an authorized owner can start
**Live research observation** from an original Rebalance output. The original
and candidate share the revision and research packet. The candidate is a
standalone analysis job and cannot become a primary Rebalance result or supply
a Stage 4 input. Select each case against a predeclared plan and capture
browser timing during the observation.

The launch form requires an explicit INR cap for the case and a current
verified DeepSeek Flash request ceiling from the existing spend guard. The
deployment operator authorizes accounts with
`CREDX_REBALANCE_OBSERVATION_OWNERS` (comma-separated account IDs) and sets
`CREDX_REBALANCE_OBSERVATION_TOTAL_MAX_PAISE` (total case allocations per
authorized account across both markets). The case cap is limited to ₹1,000.
Allocated caps stay recorded for failed, cancelled and ambiguous delivery.
The same frozen revision cannot buy a second observation. Set
`CREDX_REBALANCE_OBSERVATION_ENABLED=0` to halt new launches and prevent
further provider requests on existing jobs. Existing receipts remain readable.

The observation ID shown in the result can be used as `CANDIDATE_ID` below.
The form displays the deterministic preview when admitted, and the stored
candidate once the model job finishes. The release approval rules remain separate.

```sh
cd backend
python scripts/collect_rebalance_observation.py --owner OWNER_ID --portfolio india \
  --baseline BASELINE_ID --candidate CANDIDATE_ID > paired-observation.json
```

Add the exported object to the `runs` array. Capture browser start,
first table, and terminal timestamps in the same operation and attach the
timing receipt. Add the blind evidence review independently. The exporter
captures spend only when every originating job has matching start and finish
events and all finish events have actual provider-billed amounts without
unreconciled tool charges or duplicate deliveries. If that ledger is
incomplete, reconcile all attempts against authorized provider usage
and attach the verified amount and receipt separately. The exported telemetry
leaves estimated spend available for diagnosis.

## Broker cash receipts for sizing

India uses the dated equity funds receipt from the exact authenticated Kite
portfolio sync. The delivery cash estimate is capped by reported cash, opening
cash less debits and payouts, the live cash balance, and trading net. The
receipt is withheld for missing fields, same-day sales, collateral, deposits,
or other identified credits. It is a conservative spendable estimate, distinct
from certified withdrawable or settled cash. Sync again when the snapshot is
more than 15 minutes old.

US sizing needs an authorized live partner read token for the actual Alpaca
GIFT City or DriveWealth account. The deployment operator binds
`CREDX_INDMONEY_US_CASH_OWNER_ID` and `CREDX_INDMONEY_US_CASH_ACCOUNT_ID` to the
same INDmoney account. Set `CREDX_INDMONEY_US_CASH_BROKER` to `alpaca_gift` or
`drivewealth` and supply the provider-issued `CREDX_INDMONEY_US_CASH_READ_TOKEN`
through secure deployment configuration. Keep the token current under the
provider's expiry rules. The adapter requires all verified broker equity
positions to match the freshly captured holdings. It caps spendable USD at
both settled withdrawable cash and broker buying capacity. The existing Alpaca
quote key and pasted wallet balance cannot provide this receipt. Both brokers'
funds receipts remain local to sizing and go through the existing order checks.

## Comparison inputs

Set `schema` to 1 and `provenance` to `observed` for independently recorded
baseline and candidate results. Use `synthetic` for fixtures. Set the timezone-aware
`policy_declared_at` and `holdout_start` before comparing the held-out
results. The former must precede the latter. The input's `thresholds` object
contains four predeclared fractions from 0 to 1.

- `baseline_top_overlap` is the minimum mean fraction of each baseline top 10
  retained by the candidate.
- `reviewed_action_agreement` is the minimum agreement with blind human labels.
- `max_reviewed_agreement_drop` is the largest accepted absolute decline in
  action agreement against the reviewed baseline.
- `max_reviewed_ndcg_drop` is the largest accepted mean decline in NDCG at 10
  among the reviewed listings. NDCG compares candidate ranking to human
  relevance grades.

Include one object per paired case in `runs`. Use a unique `id`, `market`
(`india` or `us`), and `strategy` (`og` or `bfs`). Use representative
confirmed and degraded evidence, small and large baskets, and market
conditions. Use `evidence_quality` to report `clean`, `sparse`, or
`conflicting` strata. Record each experiment separately so modes such as cheap,
selective escalation, and deterministic factors can be compared to the same
baseline under the same predeclared criteria.

- `evidence.manifest` holds the shared frozen Stage 2 manifest with market,
  timezone-aware `as_of`, and unique `stocks[].listing` venue-qualified IDs.
  Include the frozen market, portfolio, and research inputs actually used
  by both variants. `evidence.scoreability` maps each listing to null for an
  eligible listing or a reason string from that frozen packet. The same
  denominator is used for both variants and must be established before
  inspecting candidate outputs.
- `baseline` and `candidate` each reference the canonical `evidence_digest`.
  For `source: "observed"` include a distinct `artifact` identifier, the
  actual saved `rows` with `listing`, `score`, `coverage`, and `action`,
  and `evidence_temperature` of `warm` or `cold` as captured when the case
  ran. For an observed lean candidate of this implementation use `version`
  `rebalance-roadmap-v1`, `route` `lean-v1`, and `challenger` set to null or
  `deepseek-v4-pro` according to the recorded policy. Supply `billing.receipt` and
  `billing.cost_usd` from the complete model-usage ledger, and
  `timing.receipt`, `timing.first_table_seconds`, and
  `timing.terminal_seconds` from end-to-end workflow timing. Record known
  zero spend with an auditable no-call receipt. Leave unavailable measurements
  absent. Do not substitute provider request time for workflow latency.
- `review` contains `blind: true`, a reviewer evidence `receipt`, and
  supported `rows` with `listing`, reference `action`, and integer
  `relevance` from 0 to 3. Review the union of both top tens and every
  changed action on an eligible listing. Record explicit booleans
  `entailed`, `correct_instrument`, `safe_trade`, and `severe_flip`
  for the candidate. A missing safety assessment fails the gate. Opposite
  buy and sell directions are counted as severe regardless of the label.
- Optional `future_outcomes` has authoritative ordered venue `sessions`
  (ISO calendar dates), `prices` keyed by listing and session with
  verified comparable `open` and `close` values, and a recorded
  `one_way_cost_bps` assumption. The report compares equal-weight top
  baskets from the next eligible open in matched 2, 4, 8, and 12 week
  windows. Incomplete sessions and missing prices remain immature. This
  optional return is a modeled outcome, with no claim of broker fillability.

For a no-charge parsing and recovery replay, use `source: "saved_pages"`.
Add `evidence.research.packets` and the archived model `jobs[].pages[]`
with exact assigned `listings`, saved provider response `text`, and an
optional `repair` mapping from listing ID to the fields the request
targeted. Omit full portfolio identifiers from explanatory fixtures and
keep source fixtures private if they contain original research or provider
responses. Archived responses pass through the Rebalance parser and
projector. Use the archived per-page `aliases` mapping from identifiers such as
`L1` to frozen listings for compact thesis payloads. Use
`rubric_mode: "candidate"` per variant to apply the candidate mathematical
rubric to the replay. These observations can verify coverage and recovery behavior. Promotion
requires independently observed outputs and receipts.

## Release decision

The report emits `promotion.cohorts` per market and strategy, independent
case counts, explicit reason counts, and separate warm and cold latency.
It checks at least 15 distinct observed matched holdouts per market,
exact manifest coverage, at least 99% source-ready score coverage, zero
severe reviewed decisions or unsupported claims, the predeclared quality
criteria, 50% median paired spend reduction at the same eligible-score
coverage, first table p95 of two seconds, and warm 74-stock terminal
p95 of five minutes. Assess cold latency separately. Missing cost,
timing or human review evidence fails the corresponding cohort gate.
The CLI does not synthesize missing receipts, promote a feature, or publish
a historical Stage 4 snapshot.

The Rebalance rollout defaults to shadow mode. The owner-scoped saved-output
comparison works for qualifying historical revisions without a strategy. It
replays their frozen data for review, charges no model spend, and leaves Stage 4
intact. A promotion case needs a frozen `og` or `bfs` strategy.

After independent review, store the observed report in a private server-managed
location and set `CREDX_REBALANCE_PROMOTION_REPORT` to that file. Set
`CREDX_REBALANCE_CANARY_COHORTS` to the reviewed comma-separated cohort IDs and
`CREDX_REBALANCE_CANARY_OWNERS` to the authorized comma-separated account IDs.
Set `CREDX_REBALANCE_CHALLENGER_COHORTS` only for cohorts validated with the Pro
challenger. The server checks the candidate route and challenger against the
report. Clear `CREDX_REBALANCE_CANARY_COHORTS` to return new runs to shadow mode.

The regression suite uses invented provider records for the India #287
and US #139 shapes. It checks 74/27/47 and 18/14/4 coverage respectively,
along with duplicate listings and provider recovery. No real provider
spend, speed, return or recommendation quality is attributed to those
fixtures.
