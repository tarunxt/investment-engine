# CAP1 — offline dated SEC share-fact qualification (27 Dec 2026)

**Status: draft, not a qualified capitalization source or a production change.**
PR #1993 recovered 25/25 held identities in US #193, publishing a separate
analysis-only revision #3503 / final #3508 (35 admitted, 0/35 scored, no
orders). It did not establish current class capitalization or repair the
three failed rule sources. This candidate addresses one engineering dependency
of an independently sourced, no-cost price + share-fact approach only.

## Frozen acceptance

| Gate | Check | Status |
| --- | --- | --- |
| S1 | Bounded extracted XBRL instance, official accession/CIK/acceptance timestamp and raw hash; no DTD/network/schema loading; exact DEI namespace | PASS on three approved authentic samples: identical HTTP 200, official index size, raw hash and successful revised parsing. Broader source coverage remains unqualified. |
| S2 | Join exact cover trading symbol, common-equity title and listing MIC to the **same expanded class-axis/member QName**, independent of context ID and date; require exact required filing period | PASS on five exact authentic class/venue targets across XNAS/XNYS/XASE; no class or alias guessing. Broader universe remains untested. |
| S3 | Dated DEI shares-outstanding instant only; true shares units, positive integral value, preserve XBRL rounding metadata; reject duplicates, wrong issuer, ambiguous class, non-common and depositary receipts | PASS on five authentic dated facts and correct GOOGM depositary/preferred refusal, plus 15 local tests; no inferred shares or cap. |
| S4 | Verify authenticated official latest accepted filing/instance against the original SEC submission and other disclosed shares; include actual public dissemination (not just acceptance) before cutoff, class changes, actual raw USD close, share issuance/buybacks, splits, conversions, ADR ratio, and complete intervening action/share-change evidence | OPEN; reported share count is **not** same-session shares. Negative corporate-action query is not proof of unchanged shares |
| S5 | Actual existing free provider entitlement, permitted owner-only hosted derivation, cache/retention, hard no-overage, exact 3-venue current complete market cap receipts, raw floors 1000/500/50 and eligible 500/250/25, <=4 calendar days and latest completed session, <=20% coverage regression | OPEN; no provider activation, no source permission assumed, no weakened validator or fake Nasdaq receipts |
| S6 | Exact-head integration/full CI; current production SHA/rollback and scheduler/recovery containment; real no-paid all three US rules, merge, scorecards, Final and V1/V2; India regression; persisted current run provenance and documented exclusions | OPEN; no merge or deployment until qualified source and downstream acceptance are feasible |

## Evidence

SEC EDGAR XBRL Guide, 20 Nov 2026, §§3.2.3 and 3.2.4:
https://www.sec.gov/files/edgar/filer-information/specifications/xbrl-guide-2026-11-20.pdf
describes instant DEI common shares, undimensioned single-class and class-axis
contexts for multiple classes. SEC cautions about incorrect share fact scaling:
https://www.sec.gov/newsroom/whats-new/osd-announcement-2210-dqreminder-entitycommonstocksharesoutstanding

The public SEC rendered cover reports supply these independently readable
examples (all facts **as reported** on the stated date, not current cap):

* Alphabet, 21 Oct 2026: GOOGL Class A 5.888bn, GOOG Class C 5.579bn, unlisted
  Class B 827m; the published financial report reports in millions.
  https://www.sec.gov/Archives/edgar/data/1652044/000165204426000084/R1.htm
  https://www.sec.gov/Archives/edgar/data/1652044/000165204426000084/goog-20260930.htm
* Berkshire Hathaway, 28 Oct 2026: BRK.A 480,476 and BRK.B 1,403,805,594.
  https://www.sec.gov/Archives/edgar/data/1067983/000119312526452412/R1.htm
* SEC uses the NYSEAMER exchange code (example public FLYX extract):
  https://www.sec.gov/Archives/edgar/data/1843973/000184397326000013/flyx-20251231_htm.xml

The unit tests are deliberately synthetic minimal instances modeled on the
public reported values; they do not claim to be exact SEC XML or authentic
filing receipts. Initial qualification did not retrieve the public extracted XML. The later
approved three-document probe below establishes raw retrieval and observed
facts. The separately approved retest below also establishes successful
corrected authentic parsing on these samples. The parser intentionally
rejects cover/share axis differences, unsupported qualified contexts, amended
filings, ADRs, ambiguous symbols, and conflicting facts rather than guessing.

The module returns dated reported share evidence, *not* prices, capitalization,
eligible roster, or historical #193 repairs. It has no runtime callers,
provider calls, Redis/config writes, job dispatch, API route, DB or scheduler
changes. No paid APIs, paid workflows or broker orders are authorized.

Alpaca ticket 426453 human confirmation remains pending; the preceding
AI-generated reply is not independently confirmed entitlement. Existing CAP1
provider follow-up remains in place. Do not repeat historical recovery or
relabel a date. No production release should be initiated from this draft.

## Local validation

`PYTHONPATH=. python -m unittest discover -s tests -p test_us_sec_filing_shares.py -v`
from `backend`: 13 tests passed; Python compilation passed. Tests cover
distinct share classes and precision, exact exchange and symbol, issuer-total
rejection, class/receipt/period/units/precision/date errors, duplicate class
facts, namespace spoofing and DTD/malformed refusal. Full CI and real-source
acceptance are distinct, not implied by these tests.

## Approved authentic-source probe — 27 Dec 2026

One bounded AWS Systems Manager invocation
`bbe03933-8ec2-414f-9e03-845b24499640` (Success / exit 0, no stderr)
used the original draft parser SHA256
`f46299a9bf26309410ad90ccac4ac8cd10329616e8b302af08cf0259a102296a`.
Only three official SEC extracted XML URLs were requested (no redirects or
retries); raw bytes remained in process memory. No production service or
repository code was executed from a deployed release, no network beyond the
three public sources was used by the probe, and no DB/cache/worker/order
writes were made. Each returned HTTP 200 and matched the official index
byte length.

| CIK | Accession | Bytes | SHA256 |
| --- | --- | ---: | --- |
| 1652044 | 0001652044-26-000084 | 3161339 | 6852dda6a5ebc0d953bb5341a3a1f5b84422206df56bc3a6f5aea9b69cbb84da |
| 1067983 | 0001193125-26-452412 | 7944321 | c7fa013d93b0e7dff96451421a95b732df0d8690b1feb88a7d88f0bff69c2a29 |
| 1843973 | 0001193125-26-456915 | 4054927 | 2e9748c694cdde61f0c816dcdfd72922639e85eef6a125c374c65100c817c98f |

Exact public extracted instances:
* https://www.sec.gov/Archives/edgar/data/1652044/000165204426000084/goog-20260930_htm.xml
* https://www.sec.gov/Archives/edgar/data/1067983/000119312526452412/brka-20260930_htm.xml
* https://www.sec.gov/Archives/edgar/data/1843973/000119312526456915/flyx-20260930_htm.xml

The following are directly observed DEI fact values, not successful parser
outputs, current shares, current capitalization or issuer market cap:

| Security | MIC | Reported on | Shares as reported | Decimals | Original parser |
| --- | --- | --- | ---: | --- | --- |
| GOOGL | XNAS | 2026-10-21 | 5,888,000,000 | -6 | Refused |
| GOOG | XNAS | 2026-10-21 | 5,579,000,000 | -6 | Refused |
| BRK.A | XNYS | 2026-10-28 | 480,476 | INF | Refused |
| BRK.B | XNYS | 2026-10-28 | 1,403,805,594 | INF | Refused |
| FLYX | XASE | 2026-10-31 | 54,228,914 | INF | Refused |

Observed but unlisted class facts: Alphabet B 827,000,000 and FLYX B
49,930,000. GOOGM depositary/preferred security was correctly refused.
Acceptance timestamps from the official filing indices were 2026-10-28
20:29:06 EDT, 2026-11-09 06:01:15 EST, and 2026-11-12 07:15:06 EST,
respectively. These all precede the selected 2026-12-24 18:00 UTC cutoff
by weeks, but earlier historical replay must check actual dissemination
rather than relying solely on EDGAR acceptance (especially after-hours).

All five common targets failed `Unqualified XBRL QName`. The observed
stock-class dimensions/members contain prefixes, so the remaining likely
failure is an unprefixed unit measure. The probe did not print the measure
lexical value or namespace scope; exact failure location must be confirmed
on repeat authentic samples. The existing parser required a colon for every
QName, contrary to XML Schema QName resolution using the element's in-scope
default namespace (https://www.w3.org/TR/xmlschema11-2/#QName). The correction
resolves the actual in-scope default for unprefixed values only, preserves
exact namespace checks and refuses absent or wrong namespace, malformed
values, and inappropriate classes.

Revised local minimal fixture tests: 15/15 pass, including the five observed
common share-context shapes, unprefixed default-namespace measures, local
namespace overrides, wrong/unbound namespace rejection and GOOGM rejection.
Python compilation passed. Revised parser SHA256:
`a851d3b9520313c77b81955d0c9288463ef7cf124dccc2ef88b267a8ced4e026`.
These are minimal reconstructions, not a second raw-file test. The original
draft's full CI ran 12 successful jobs, but that does not override the
original authentic failure. At this point a separate authorized raw retest was required to close
S1–S3 on the samples; its results follow. S4–S6 remain independently blocked.
No production deployment or runtime integration is appropriate yet.

## Corrected authentic-source retest — 27 Dec 2026

Separate user-approved bounded invocation
`a1986a5d-9c17-49b6-abe2-fd349983e138` completed Success (exit 0, empty stderr).
Corrected source SHA256:
`a851d3b9520313c77b81955d0c9288463ef7cf124dccc2ef88b267a8ced4e026`
matches the tested code blob in PR #1994
(`d3cd62eedff677018642ba01f21dc9849d4b151c`).
All 3/3 sources returned HTTP 200 and exactly matched the previous byte
lengths AND SHA256. Each actual measure was unprefixed `shares`, with in-scope
default namespace `http://www.xbrl.org/2003/instance`. Resolution to that
namespace plus local name `shares` was directly observed in each instance.
This confirms the parser root cause, rather than merely inferring it.

| Security | MIC | Expanded class member (namespace suffix / local name) | Reported on | Shares as reported | Decimals | Corrected parser |
| --- | --- | --- | --- | ---: | --- | --- |
| GOOGL | XNAS | us-gaap/2026 / CommonClassAMember | 2026-10-21 | 5,888,000,000 | -6 | PASS |
| GOOG | XNAS | google.com/20260930 / CapitalClassCMember | 2026-10-21 | 5,579,000,000 | -6 | PASS |
| BRK.A | XNYS | us-gaap/2026 / CommonClassAMember | 2026-10-28 | 480,476 | INF | PASS |
| BRK.B | XNYS | us-gaap/2026 / CommonClassBMember | 2026-10-28 | 1,403,805,594 | INF | PASS |
| FLYX | XASE | us-gaap/2026 / CommonClassAMember | 2026-10-31 | 54,228,914 | INF | PASS |
| GOOGM | XNAS | depositary/preferred | — | — | — | PASS — refused |

All five successful results use expanded
`http://fasb.org/us-gaap/2026` / `StatementClassOfStockAxis`.
GOOGM returned `Not the exact common equity and exchange`, as required.
No additional raw file requests, retries, persisted inputs, portfolio
data, credentials, paid calls, broker orders or production runtime changes.

**S1–S3 sample qualification passed (not universe-wide verification).
S4–S6 remain open.** The reported values are October filing facts; none is
a December same-session share count, issuer cap, class cap, or eligible
roster receipt. Do not multiply by a modern price and present the result
as verified current cap. Corporate-action/share issuance evidence, entitled
free closes, venue roster and freshness/coverage floors must be independently
qualified. Keep PR #1994 draft; no production deployment.

## Offline direct-input integrity guard — 27 Dec 2026

Source-schema qualification identified a distinct date trap: Nasdaq's public
file specification distinguishes its File Effective Date (start of day,
not trade date) from Total Shares Outstanding Date; a file updated today
does not prove today's economic shares outstanding. See the official
Nasdaq Trader specifications:
https://nasdaqtrader.com/content/technicalSupport/specifications/dataproducts/fdcompletespec.pdf
and the SEC's 2026 Nasdaq proprietary data rule-filing disclosures:
https://www.sec.gov/files/rules/sro/nasdaq/2026/34-106034.pdf.
Free directory accessibility does not establish rights, complete class-level
shares or actual observed entitlement for a current price-plus-shares feed.

An isolated, non-runtime input checker has been added for a possible *direct*
common-class end-of-session receipt path (not for rolling SEC filing facts).
It requires an exact frozen CIK/symbol/MIC/expanded class identity on both
inputs, actual identical economic effective session, timezone-aware receipt
availability and observation bounded by the selected completed-session
cutoff, raw receipt bytes matching their SHA256, exact positive integral
shares explicitly measured at that session's close, and an unadjusted
official USD close supplied as a finite positive Decimal. It refuses prior
share dates, proxies, rounded facts, issuer totals, float, ADR inference,
display-only prices, mismatched class, and invalid raw receipts. The result is
explicitly typed as unadmitted offline arithmetic; no runtime callers,
provider requests, cache writes, scoring, eligibility or order paths exist.
Input strings, hashes and timestamps do not authenticate provider assertions:
source provenance, usage rights, exchange calendar, evidence of share/action
completeness and independent roster/coverage qualification remain required.
The exact arithmetic does not depend on process Decimal rounding settings.
Local tests: 26/26 total, including 11 new synthetic guard tests; these are
not authentic source or coverage evidence. S4–S6 remain open, and production
activation/deployment is not authorized by these tests.


## Additional source and live publication checkpoint — 27 Dec 2026 IST

The existing CAP1 provider correspondence was rechecked; no new qualifying human reply appeared. Equibles' owner-only free usage confirmation does not supply exact dated class coverage; Alpaca ticket 426453 still awaits human entitlement confirmation.

A new public documentation candidate, Massive Stocks Basic (formerly Polygon), offers USD 0/month, five REST calls/minute, two years of history, reference and corporate-action data. Its grouped daily bars return one bulk date of unadjusted prices with `adjusted=false`, available after 20:15 ET on the free plan (a completed-session candidate, not an observed entitled source):

* https://massive.com/pricing
* https://massive.com/knowledge-base/article/how-can-i-get-the-daily-prices-for-all-stocks-using-massives-market-data
* https://massive.com/knowledge-base/article/on-the-free-basic-plan-when-can-i-pull-the-previous-trading-days-data
* https://massive.com/docs/rest/stocks/tickers/ticker-overview

The documented `market_cap` uses weighted outstanding shares, including converted other classes; `share_class_shares_outstanding` is separate, optional, and the ticker overview request date is not proof that the recorded share count was measured at session close. Do not admit either weighted/shares-derived cap or silent prior facts. Splits and dividends alone cannot prove all issuance, buyback and conversion activity. The provider's market-data terms restrict non-display and derived use absent specific licensing: https://massive.com/terms/market_data_terms.pdf (sections 2, 5). No runtime use, account, test, API activation, or permission inferred. Written free entitlement and authentic exact class/session/coverage samples remain required. S4–S6 OPEN; no change to CAP1 floors or admission.

Independent production observation on deployed main 79703ba97f6aaf9fc516cd9057befa6b4a8555ea: US #194 native historical receipt published 27 Dec 23:03 IST, 50/50 checkpoints, 20/50 frozen universe provisionally assessed, 13/25 holdings provisional, 12/25 unassessed, 0 complete; same exact saved receipt, no paid replay. Stage 2 remains 34 verified listings, 1/4 usable sources, 3 failures; all four scorecards 0/34 complete, Stage 4 partial/analysis-only and zero executable orders. India 21:00 periodic native receipt published 21:15 IST, 31/31 evidence checkpoints, 0 complete/provisional and 31 unassessed; cancelled #363 still not eligible for automatic recovery. Checkpoint collection and publication are not full evidence quality or complete rebalance. No new paid calls/runs, orders, security or containment changes.
