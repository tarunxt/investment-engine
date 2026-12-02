"""US market evidence for the common Rebalance readiness and scoring paths."""
import asyncio
from datetime import datetime

from . import us_market
from .financials_us import rebalance_reports
from .rebalance_evidence import build


async def collect(manifest, previous=None):
    cutoff = datetime.fromisoformat(manifest["as_of"])
    stocks = manifest["stocks"]
    keys = [stock["listing"] for stock in stocks]
    (schedule, bars), issuers = await asyncio.gather(
        us_market.histories(keys, cutoff, 200, previous, owner=manifest.get("owner_id")),
        us_market.issuer_packets(keys, cutoff, documents=True, facts=True),
    )
    history = {
        "listings": {key: list(bars[key].values()) for key in keys},
        "calendars": {stock["exchange"]: schedule for stock in stocks},
        "technical": {},
    }
    news = {"listings": {}}
    reports, diagnostics = {}, {}
    for key in keys:
        latest = (bars[key].get(next(reversed(schedule))) or {}) if schedule else {}
        history["technical"][key] = {"sources": {"stock": {
            "instrument": key if bars[key] else None, "action_url": latest.get("url"), "actions": [],
        }}}
        issuer = issuers.get(key, {})
        reports[key] = rebalance_reports(issuer, cutoff)
        news["listings"][key] = [{**document, "kind": "exchange_notice", "summary": document["excerpt"]}
                                 for document in issuer.get("documents", [])]
        diagnostics[key] = {"verified_listing": key, "history": None if latest else "Verified latest US close missing",
                            "filings": [] if reports[key] else [issuer.get("issue") or "No comparable SEC USD financials"]}
    packets = build(stocks, history, news, long_history={}, reports=reports,
                    as_of=manifest["as_of"], diagnostics=diagnostics)
    for packet in packets.values():
        packet["market"] = "us"
    return {"version": 4, "readiness_version": 1, "packets": packets, "listings": history["listings"],
            "notices": sorted({reason for d in diagnostics.values() for reason in d["filings"]})}
