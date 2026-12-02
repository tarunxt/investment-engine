"""US market evidence for the common Rebalance readiness and scoring paths."""
import asyncio
from datetime import datetime, timezone

from . import us_market
from .bottom_us import expected_issuer_ids
from .financials_us import rebalance_reports
from .rebalance_evidence import build, collect_source


async def collect(manifest, previous=None, *, refresh=False):
    cutoff = datetime.fromisoformat(manifest["as_of"])
    stocks = manifest["stocks"]
    keys = [stock["listing"] for stock in stocks]
    identities = {stock["listing"]: stock["identity"] for stock in stocks
                  if isinstance(stock.get("identity"), str) and stock["identity"].startswith("us:")}
    (schedule, bars), issuers = await asyncio.gather(
        collect_source(us_market.histories(keys, cutoff, 200, previous, owner=manifest.get("owner_id"),
                                           bottom_identities=identities),
                       (us_market.sessions(cutoff, 200), {}), "US price history"),
        collect_source(us_market.issuer_packets(keys, cutoff, documents=True, facts=True,
                                                expected_ciks=expected_issuer_ids(stocks)),
                       {}, "US issuer filings"),
    )
    history = {
        "listings": {key: list(bars.get(key, {}).values()) for key in keys},
        "calendars": {stock["exchange"]: schedule for stock in stocks},
        "technical": {},
    }
    news = {"listings": {}}
    reports, diagnostics = {}, {}
    last_session = max(schedule, default=None)
    for key in keys:
        listing_bars = bars.get(key, {})
        latest = listing_bars.get(last_session, {})
        history["technical"][key] = {"sources": {"stock": {
            "instrument": identities.get(key) or (key if listing_bars else None),
            "action_url": latest.get("url"), "actions": [],
        }}}
        issuer = issuers.get(key, {})
        reports[key] = rebalance_reports(issuer, cutoff)
        news["listings"][key] = [{**document, "kind": "exchange_notice", "summary": document["excerpt"]}
                                 for document in issuer.get("documents", [])]
        diagnostics[key] = {"verified_listing": key, "history": None if latest else "Verified latest US close missing",
                            "filings": [] if reports[key] else [issuer.get("issue") or "No comparable SEC USD financials"]}
    packets = build(stocks, history, news, long_history={}, reports=reports,
                    as_of=manifest["as_of"], diagnostics=diagnostics,
                    recovery_as_of=datetime.now(timezone.utc) if refresh else None)
    for packet in packets.values():
        packet["market"] = "us"
    return {"version": 4, "readiness_version": 1, "as_of": manifest["as_of"], "packets": packets, "listings": history["listings"],
            "notices": sorted({reason for d in diagnostics.values() for reason in d["filings"]})}
