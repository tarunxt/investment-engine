"""Freeze one bounded, archive-only shadow protection record per input revision."""
import asyncio
import logging

from sqlalchemy.exc import SQLAlchemyError

from app.domains.portfolio_events.protective_setups import CARDS, VERSION, candidates, missing
from . import market_archive
from .og_advice_sources import manifest_identity
from .protective_history import read_history

log = logging.getLogger(__name__)


async def freeze_shadow(db, manifest, *, known_at=None, us_witnesses=()):
    market = manifest["market"]
    cutoff = market_archive.timestamp(manifest.get("as_of"))
    stocks = manifest.get("stocks", [])
    identities = {stock["listing"]: manifest_identity(stock, market) for stock in stocks}
    evidence, diagnostics, blocker = {}, {}, None
    if cutoff:
        try:
            async with db.begin_nested():
                async with asyncio.timeout(5):
                    evidence, diagnostics = await read_history(db, market, identities, cutoff, known_at or cutoff,
                                                               us_witnesses=us_witnesses)
        except (SQLAlchemyError, TimeoutError, OSError, ValueError, TypeError, KeyError):
            log.warning("Shadow protection archive read unavailable for run %s",
                        manifest.get("sequence"), exc_info=True)
            blocker = "Verified daily chart archive could not be read within its bounded window."
    else:
        blocker = "Immutable input cutoff unavailable."
    rows = []
    for stock in stocks:
        listing, identity = stock["listing"], identities[stock["listing"]]
        observation = evidence.get(listing)
        if blocker or not market_archive.identity_matches(market, listing, identity):
            proposals = {card: missing(card, listing, identity, blocker or "Exact listing identity unverified")
                         for card in CARDS}
        else:
            try:
                proposals = candidates(market, listing, identity, observation, cutoff=cutoff)
                if not observation and diagnostics.get(listing, {}).get("reason"):
                    for proposal in proposals.values():
                        proposal["reason"] = diagnostics[listing]["reason"]
            except (ValueError, TypeError, KeyError, ArithmeticError):
                log.warning("Shadow protection calculation unavailable for %s", listing, exc_info=True)
                proposals = {card: missing(card, listing, identity, "Structural evidence failed validation") for card in CARDS}
        for proposal in proposals.values():
            proposal["holding_status"] = "Held" if stock.get("origin") in ("holding", "both") else "Contender"
            proposal["market"] = market
            proposal["currency"] = "INR" if market == "india" else "USD"
            proposal["input_cutoff"] = cutoff.isoformat() if cutoff else None
            proposal["history_diagnostic"] = diagnostics.get(listing)
            proposal["observation_cutoff"] = market_archive.timestamp(known_at or cutoff).isoformat() if cutoff else None
            proposal["bar_revision"] = market_archive.version(observation["bars"]) if observation and observation.get("bars") else None
        rows.append({**stock, "protective_setup_proposals": {
            "policy": VERSION, "review_only": True, "status": "Evidence Pending",
            "active_level": None, "initial_level": None, "previous_level": None,
            "reason": "No independently calibrated active protection. Original verified entry thesis must be reviewed.",
            "proposals": proposals,
        }})
    return rows


def card_output(manifest, card):
    market = manifest["market"]
    rows = []
    for stock in manifest.get("stocks", []):
        proposal = (stock.get("protective_setup_proposals") or {}).get("proposals", {}).get(card)
        if proposal is None:
            proposal = missing(card, stock["listing"], manifest_identity(stock, market),
                               "No shadow protection receipt for this saved input revision.")
            proposal.update(market=market, currency="INR" if market == "india" else "USD")
        rows.append({**proposal, "holding_status": "Held" if stock.get("origin") in ("holding", "both") else "Contender"})
    return {"policy": VERSION, "review_only": True, "rows": rows, "input_count": len(rows),
            "known_supports": sum(row["status"] == "Shadow support" for row in rows)}
