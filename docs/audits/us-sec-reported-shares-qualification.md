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
| S1 | Bounded extracted XBRL instance, official accession/CIK/acceptance timestamp and raw hash; no DTD/network/schema loading; exact DEI namespace | Local fixture tests pass; official extracted-instance retrieval and source receipt validation still required |
| S2 | Join exact cover trading symbol, common-equity title and listing MIC to the **same expanded class-axis/member QName**, independent of context ID and date; require exact required filing period | Local fixture tests pass; no ticker alias guessing or issuer aggregate across classes |
| S3 | Dated DEI shares-outstanding instant only; true shares units, positive integral value, preserve XBRL rounding metadata; reject duplicates, wrong issuer, ambiguous class, non-common and depositary receipts | Local fixture tests pass; no inferred ADS conversion, weighted average, or issuer-summed shares |
| S4 | Verify authenticated official latest accepted filing/instance against the original SEC submission and other disclosed shares; include filing acceptance cutoff, class changes, actual raw USD close, share issuance/buybacks, splits, conversions, ADR ratio, and complete intervening action/share-change evidence | OPEN; reported share count is **not** same-session shares. Negative corporate-action query is not proof of unchanged shares |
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
filing receipts. The public extracted XML was not retrievable in this evidence
session. Production sample coverage, actual acceptance timestamps, raw filing
receipt and source authenticity remain mandatory. The parser intentionally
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
