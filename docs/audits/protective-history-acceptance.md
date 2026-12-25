# Protective history acceptance - 25 December 2026

Scope was frozen as PH-01 through PH-13 before this follow-up. This is a
requirement-level verification of historical protection research, not admission
of active stops or completion of the independent Threat Analysis/directory work.

## Runtime and data evidence

Original implementation: [PR 1957](https://github.com/tarunxt/investment-engine/pull/1957),
merge `330be6e9af454bb1e1efc1e8d4390d8e3430f8d0`, reviewed full-stack
[release 51757301268](https://github.com/tarunxt/investment-engine/actions/runs/51757301268).
Current live verification observed frontend and backend checkout
`bfdf6a8d49d125bf0a841d977933a2d2bcfacfc6`, healthy readiness, and exact
protection-module hashes matching that source. Later Threat navigation 1958
and Swing persistence 1955 are preserved. Read-only SSM evidence:
`bfeb13e4-7bd9-4921-92d5-1729c0f5a61e`. Original input and attempt digests
remain unchanged. No schema change is needed for this follow-up.

| Requirements | Concrete regression | Fresh authenticated/live evidence | Disposition |
|---|---|---|---|
| PH-01, PH-05 | `test_denominators_separate_na_and_unknown_and_held_contenders`, portfolio risk coverage tests | India input 3378/research 3392: 110 listings, 31 held, 79 contenders; completed US input 3349/research 3394: 46 listings, 25 held, 21 contenders | Verified for saved runs; current US capture remains partial |
| PH-02, PH-03 | `test_complete_sixty_suffix_survives_missing_older_action_coverage`, `test_incomplete_history_stays_explicit`, `test_special_session_reparse_is_a_later_version_not_original_evidence`, `test_valid_corporate_action_is_applied_once` | Saved history diagnostics retain exact venue, 60+ adjusted completed sessions, dates, normalization and source revisions | Verified; threshold remains 60 |
| PH-04 | `test_us_new_short_refresh_does_not_fracture_complete_adjusted_capture`, `test_us_broad_stale_captures_cannot_crowd_out_valid_recent_suffix`, `test_later_research_requires_exact_complete_archived_capture_witness` | US coherent captures and input-bound later-research witnesses retained; requests bounded to existing free routes | Verified archive/research behavior; no new provider request in this follow-up |
| PH-05, PH-08 | `test_valid_history_but_unconfirmed_setup_is_na_not_missing_input` | India attempts 3379/3380/3381/3382 show original supports 76/23/43/2 beside research 110/34/49/6. US attempts 3350/3351/3352/3353 show research 46/9/2/12. Full 110/46 denominators and N/A reasons verified; both markets persist after refresh with no observed console errors | Verified |
| PH-06 | `test_research_receipt_preserves_original_scores_and_deduplicates` | Production digest comparison is true; research receipts remain 3392/3394; original numerical attempts unchanged | Verified |
| PH-07 | Protective math/runtime and research-grid tests | Source-precise 724-record private export and evidence JSON remain separate from active levels; unsupported ticks/levels blank | Verified saved research; calibration is not claimed |
| PH-09 | Exact capture/identity projection tests in `test_portfolio_risk.py` | India Exit Scans has 31/31 exact links to 3392; current US snapshot 150 has 4/25 resolved and all 21 gaps displayed, no Stage 3 input for interrupted run 188 | India verified; current US blocked on independent verified roster/input |
| PH-10 | `test_single_ist_schedule_and_recovery_boundary`, frozen Stage 2 handoff and explicit expiry checks in both markets | Existing recovery containment retained; worker and beat inactive; active levels/events zero; technical and threat admission blocked | Guard preservation verified; live activation and periodic publication remain blocked |
| PH-11 | Existing deployment/rollback and migration release gates | Current served fingerprint and backend source match bfdf6a8d; readiness 200; previous verified release 51763429566 retained | Verified pre-release baseline; record this follow-up release separately |
| PH-12 | A5/A7/A10/A11 history controls and clock-consistency prevention | Master Audit Instructions retains H1 and later S1 additions; second Master requires a current protective-history checkpoint. A5/A7/A10/A11 PDFs must retain their later revisions | Update/readback tracked separately; never count as an audit occurrence |
| PH-13 | Export identity/count/precision/checksum validation | 724 records = 440 India #358 + 184 US #187 + 100 current-US capture records, saved privately with summary/evidence | Verified historical snapshot; not a claim of current complete US coverage |

Result links: [India CSV](https://cred-x.in/console/zerodha/scorecards/library/csv-scorecard?tab=output&attempt=3379),
[US CSV](https://cred-x.in/console/indmoney-us/scorecards/library/csv-scorecard?tab=output&attempt=3350),
[India Exit Scans](https://cred-x.in/console/zerodha#exit-scans),
[US Exit Scans](https://cred-x.in/console/indmoney-us#exit-scans).

## Confirmed regression fixture defect

The native relay fixture froze request creation and route clocks, but omitted
the shared read projection clock introduced by the later navigation work.
After the fixed fixture date passed, a newly created test request appeared
expired and both market handoff tests failed. Freeze the read projection to the
same clock and explicitly advance it past the deadline to verify the real
expiry remains visible. This changes tests only; production expiry, containment,
scores, orders and activation rules are unchanged.

Pre-fix result: 102 passed, 2 failed. Corrected targeted protection/native
integration result: 104 passed and 5 subtests passed. Require exact-head remote
checks and the established release path before closing the fixture change.

Integration checkpoint: parallel PR 1959 independently added the shared fixture
clock while preserving verified primary citations. Its changes are retained;
this follow-up adds the explicit before/after-expiry assertions and acceptance
record. The combined source based on `637ae3617d1f62ba13c83c5d07091d99195722ad`
passes 108 tests and 5 subtests. Do not replace the citation regressions or count
the same clock correction as a separate production fix.

## Remaining independent gates

Current US run 188 is interrupted and has no accepted Stage 3 input. Do not
restart it or attach completed run 187's research to snapshot 150. Next eligible
coverage check follows a separately verified current US roster/input.
Independent after-cost holdout, qualified membership/tick/session/feed and
lifecycle admission, genuine incident and live delivery acceptance remain open.
Zero events is not a risk-clearance signal. No new costs, access rules,
subscriptions, alerts, schedules or broker orders are authorized by this record.
