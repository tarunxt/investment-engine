"""Recover current US rule inputs for the exact merged workflow roster."""
import asyncio
import json
import logging
from datetime import datetime, timezone

import httpx

from app.domains.dashboard.distribution_reference import us_directory, us_ticker
from app.domains.zerodha.upstox_quote_guard import redis_client
from .csv_scorecard_schema import US_INPUTS
from .market_archive import identity_matches, timestamp
from .research import NEW_YORK
from .run_parameter_coverage import missing_keys
from .screener_parameters import actual_number
from .us_bottom_screener import REQUEST_HEADERS
from .us_market import sessions
from .us_rule_metrics import PRICE_LOOKBACKS
from .us_rule_screeners import collect

RESOURCE = "us-og-run-parameters"  # Receipts queued before the shared worker.
UNITS = {"price": "USD", "amount": "USD", "%": "%", "number": "number", "ratio": "ratio", "shares": "shares"}
log = logging.getLogger(__name__)
# These inputs have verified sources in collect(). The remaining columns
# cannot be inferred from a missing value or substituted from another date.
OPTIONAL_SUPPORTED = {key for key, _, _ in US_INPUTS} - {
    "industry pe", "historical pe 3years", "pledged percentage",
}


def missing_supported_inputs(row):
    values = row.get("values", ())
    return {key for i, (key, _, _) in enumerate(US_INPUTS)
            if key in OPTIONAL_SUPPORTED and (i >= len(values) or values[i] is None)}


def reference_rows(stocks, directory):
    for stock in stocks:
        listing, identity = stock["listing"], stock.get("identity")
        if not identity_matches("us", listing, identity):
            continue
        security, mic, share_class = json.loads(identity[3:])
        exchange, symbol = listing.split(":", 1)
        candidates = [row for row in directory.get(us_ticker(symbol), ())
                      if (row["venue"], row["symbol"]) == (exchange, symbol)]
        ref = candidates[0] if len(candidates) == 1 else {}
        yield {**ref, "venue": exchange, "symbol": symbol, "name": stock["name"],
               "identity": {"instrument": listing, "symbol": symbol, "listing_mic": mic,
                            "security_id": security, "share_class": share_class}}


def merge_row(row, fields, close):
    values, units = list(row["values"]), list(row["units"])
    missing = set(missing_keys(row))
    history_headers = []
    for index, (key, header, measure) in enumerate(US_INPUTS):
        value, unit = fields.get(key), UNITS[measure]
        if (values[index] is None or key in missing) and actual_number(value, unit, measure, "us"):
            values[index], units[index] = value, unit
            if key in PRICE_LOOKBACKS:
                history_headers.append(header)
    result = {**row, "values": values, "units": units}
    if history_headers:
        earlier = row.get("technical_backfill") or {}
        result["technical_backfill"] = {"source": "Verified US daily history", "as_of": timestamp(close).isoformat(),
                                         "headers": list(dict.fromkeys([*earlier.get("headers", ()), *history_headers]))}
    return result


async def recover(owner, manifest, rows, cutoff):
    close = next(reversed(sessions(cutoff, 1).values()), None)
    if (pinned := timestamp(manifest.get("us_rule_market_as_of"))) and timestamp(close) != pinned:
        saved_cutoff = timestamp(manifest.get("us_rule_decision_at"))
        close = next(reversed(sessions(saved_cutoff, 1).values()), None) if saved_cutoff else None
        if timestamp(close) != pinned:
            raise ValueError("The original US screener session could not be verified.")
        cutoff = saved_cutoff
    recovered = dict(rows)
    for listing, seed in manifest["run_parameters"].get("rows", {}).items():
        if close and listing in recovered and timestamp(seed.get("as_of")) == timestamp(close):
            fields = {key: value for (key, _, _), value in zip(US_INPUTS, seed["values"], strict=True)}
            recovered[listing] = merge_row(recovered[listing], fields, close)
    pending = [stock for stock in manifest["stocks"] if missing_keys(recovered[stock["listing"]])]
    required = bool(pending)
    if not required:
        # Do one bounded, best-effort enrichment pass even when minimum
        # price/RSI/DMA coverage is already complete. Never delay publication
        # or clear valid rows merely because optional filing/history is absent.
        pending = [stock for stock in manifest["stocks"] if missing_supported_inputs(recovered[stock["listing"]])]
    if not pending:
        return recovered, {}

    async def read():
        async with redis_client() as cache, httpx.AsyncClient(timeout=7, headers=REQUEST_HEADERS) as client:
            directory = await us_directory(client, cache, cutoff.astimezone(NEW_YORK).date())
        references = list(reference_rows(pending, directory))
        market_close, observed = await collect(owner, references, cutoff, observed_at=datetime.now(timezone.utc)) if references else (None, {})
        return references, market_close, observed

    if required:
        references, market_close, observed = await read()
    else:
        try:
            async with asyncio.timeout(35):
                references, market_close, observed = await read()
        except Exception:
            log.info("Optional US run-parameter enrichment unavailable", exc_info=True)
            return recovered, {}
    identities = {ref["identity"]["instrument"] for ref in references}
    if references and (not close or timestamp(market_close) != timestamp(close)):
        if not required:
            return recovered, {}
        raise ValueError("US Stage 3 recovery needs evidence for the frozen completed session.")
    reasons = {}
    for stock in pending:
        listing = stock["listing"]
        if listing not in identities:
            if required:
                reasons[listing] = "The US exchange and share class could not be verified."
            continue
        recovered[listing] = merge_row(recovered[listing], observed.get(listing, {}), market_close)
        if missing_keys(recovered[listing]):
            reasons[listing] = "The required completed-session history is unavailable for this US listing."
    return recovered, reasons
