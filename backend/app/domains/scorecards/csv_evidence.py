"""Project the frozen import into scorecard inputs and apply measurement compatibility."""

from datetime import datetime, timedelta

from .csv_import_format import label


def attach(stock, reference, row):
    if row.get("csv") is not None:
        tier = row.get("match_tier")
        receipt = {**row["csv"], "match_tier": tier} if tier in ("strict", "relaxed") else row["csv"]
        if chart := row.get("tight_base_chart"):
            receipt = {**receipt, "tight_base_chart": chart}
        stock.setdefault("csv_inputs", {})[reference] = receipt


def unresolved(reference, output):
    return [{**entry, "origin": "contender", "screener_run": reference} for entry in output["unmatched"]]


def observations(stock, refs, cutoff):
    """Yield typed field observations, including missing, stale and untyped data."""
    if isinstance(cutoff, str):
        cutoff = datetime.fromisoformat(cutoff)
    for reference, row in stock.get("csv_inputs", {}).items():
        source = refs.get(reference, {}).get("csv")
        if not source:
            continue
        history = row.get("technical_backfill") or {}
        filled = set(history.get("headers", ()))
        issuer = row.get("issuer_backfill") or {}
        filed = set(issuer.get("headers", ()))
        csv_as_of = row["as_of"]
        csv_observed = datetime.fromisoformat(csv_as_of) if csv_as_of else None
        archive_observed = datetime.fromisoformat(history["as_of"]) if filled else None
        filing_observed = datetime.fromisoformat(issuer["as_of"]) if filed else None
        for column, value, unit in zip(source["columns"], row["values"], row["units"], strict=True):
            field = column["field"]
            archive_field = column["name"] in filled
            filing_field = column["name"] in filed
            observed = archive_observed if archive_field else filing_observed if filing_field else csv_observed
            max_age = timedelta(days=4 if field in {"price", "market_cap", "rsi_14", "volume", "relative_volume", "day_change"}
                                else 120 if field != "parameter" else 4)
            status = ("missing" if value is None else "undated" if observed is None else
                      "fresh" if timedelta(0) <= cutoff - observed <= max_age else "stale")
            yield {"field": field, "name": column["name"], "value": value, "unit": unit, "status": status,
                   "kind": "calculated" if archive_field else "imported",
                   "source": history["source"] if archive_field else issuer["source"] if filing_field else source["source"],
                   "as_of": history["as_of"] if archive_field else issuer["as_of"] if filing_field else csv_as_of,
                   "uploaded_at": source["uploaded_at"], "row": row["line"], "reference": reference,
                   "reported_listing": row.get("reported_listing")}


def compatible(stock, refs, cutoff, field, unit, *, listing_specific=False):
    """A card supplies the field, measurement unit and scope it actually consumes."""
    options = [item for item in observations(stock, refs, cutoff) if item["field"] == field and item["unit"] == unit
               and item["status"] == "fresh" and type(item["value"]) in (int, float)
               and (not listing_specific or item["reported_listing"] == stock["listing"])]
    if not options:
        return None
    newest = max(item["as_of"] for item in options)
    latest = [item for item in options if item["as_of"] == newest]
    if len({item["value"] for item in latest}) == 1:
        return latest[0]
    return None


def model_context(stock, refs, cutoff, *, custom=False):
    # Keep raw cells and arbitrary free text in the review surface. Model inputs use typed data only.
    result = []
    for item in observations(stock, refs, cutoff):
        if (item["field"] == "parameter" and not custom or item["status"] != "fresh"
                or type(item["value"]) not in (int, float)):
            continue
        result.append({"field": label(item["name"])[:80] if item["field"] == "parameter" else item["field"],
                       **{key: item[key] for key in ("value", "unit", "as_of", "source", "reference")}})
    return result


def manifest_context(manifest, keys, *, custom=False, fields=None):
    from .screener_parameters import REFERENCE, metric_columns

    refs = manifest.get("screener_runs", {})
    parameters = manifest.get("run_parameters") or {}
    uploaded = parameters.get("csv")
    run_refs = {REFERENCE: {"csv": {**uploaded, "columns": metric_columns(manifest["market"])}}} if uploaded else {}
    keys = set(keys)
    result = {}
    for stock in manifest["stocks"]:
        listing = stock["listing"]
        if listing not in keys:
            continue
        context = model_context(stock, refs, manifest["as_of"], custom=custom)
        if run_refs and (row := parameters["rows"].get(listing)):
            extra = model_context({"csv_inputs": {REFERENCE: row}}, run_refs, manifest["as_of"], custom=True)
            covered_fields = {item["field"] for item in extra}
            context = [*extra, *(item for item in context if item["field"] not in covered_fields)]
        if fields is not None:
            context = [item for item in context if item["field"] in fields]
        if context:
            result[listing] = context
    return result


def bottom_facts(stock, refs, cutoff, market, weights):
    rules = {
        "sales": ("quarterly_revenue_yoy", "%", "quarter_period", 200),
        "profit": ("quarterly_profit_yoy", "%", "quarter_period", 200),
        "leverage": ("balance_debt_to_equity", "ratio", "balance_period", 550 if market == "india" else 200),
        "roce": ("annual_roce" if market == "india" else "annual_roce_operating", "%", "annual_period", 550),
    }
    provenance = {}
    for factor, (field, unit, required_period, max_days) in rules.items():
        if not weights.get(factor) or not (item := compatible(stock, refs, cutoff, field, unit)):
            continue
        receipt = stock["csv_inputs"][item["reference"]]
        basis = label(receipt.get("reporting_basis") or "")
        if market == "india" and (item["source"] != "Screener.in" or basis != "consolidated"):
            continue
        if market == "us" and basis not in {"us gaap usd", "consolidated us gaap usd"}:
            continue
        end = receipt.get("periods", {}).get(required_period)
        if (not end or not timedelta(0) <= cutoff - datetime.fromisoformat(end) <= timedelta(days=max_days)
                or (factor == "leverage" and item["value"] < 0)):
            continue
        provenance[factor] = {**item, "period_end": end, "reporting_basis": receipt["reporting_basis"]}
    return provenance


def merge_bottom_facts(imported, provider, weights):
    if not imported:
        return provider
    facts = {**provider, **{key: item["value"] for key, item in imported.items()}}
    facts["provenance"] = {key: imported.get(key) or {"kind": "calculated" if key in {"sales", "profit", "leverage"} else "externally_fetched",
                                                      "source": provider.get("source")} if key in facts else {"kind": "missing"}
                           for key in ("sales", "profit", "leverage", "roce") if weights.get(key)}
    return facts
