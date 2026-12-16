"""Apply today's OGS scoring policy to the inputs pinned by each historical final."""
from sqlalchemy import cast, func, select
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH

from app.domains.scorecards import board, investor_profiles, storage
from app.domains.scorecards.final import SCORECARD_MEAN, redistributed_card_weights, score_listing
from app.domains.scorecards.scoring import ACTION_SCORES, R_WEIGHTS, T_WEIGHTS, favorable, number, weighted

Stage = storage.Stage


async def active_policy(db, owner, portfolio="india"):
    current = await board.read_board(db, owner, portfolio)
    policy = await db.scalar(select(Stage.summary_json["result"]["policy"]).join(storage.Workflow).where(
        storage.Workflow.user_id == owner, storage.Workflow.portfolio == portfolio, storage.of_kind("final")
    ).order_by(storage.Workflow.sequence.desc(), Stage.id.desc()).limit(1)) or {}
    name = current.get("investor_profile")
    weights = current["weights"]
    if not name and not current.get("manual_weights"):
        name = board.DEFAULT_PROFILE
        weights = investor_profiles.remaining_weights(investor_profiles.PRESETS[name], current.get("removed", ()))
    return dict(weights={**dict.fromkeys(investor_profiles.CORE, 0), **weights}, factors=policy.get("factors") or {},
                actions=policy.get("actions") or ACTION_SCORES, investor_profile=name, formula_version=investor_profiles.VERSION)


def load_inputs(session, publications, listing=None):
    # Qualify each pinned id by its owning workflow, revision and card at lookup.
    ids = {i for _, _, pins in publications for i in (pins or {}).values() if type(i) is int}
    if not ids:
        return {}
    doc = Stage.summary_json
    result = doc["result"]
    rows = result["rows"]
    if listing and session.get_bind().dialect.name == "postgresql":
        rows = func.jsonb_path_query_array(cast(rows, JSONB), cast('$[*] ? (@.listing == $listing)', JSONPATH),
                                           func.jsonb_build_object("listing", listing), type_=JSONB)
    workflows = {w for w, _, _ in publications}
    query = select(Stage.id, Stage.workflow_id, doc["revision_id"].as_integer(), doc["card"].as_string(),
                   rows, result["stage4_method"].as_string(), result["pair_counts"]["mode"].as_string()).where(
                       Stage.id.in_(ids), Stage.workflow_id.in_(workflows), storage.of_kind("attempt"))
    return {(w, rev, card, i): dict(rows=records, stage4_method=method, pair_counts={"mode": mode})
            for i, w, rev, card, records, method, mode in session.execute(query) if isinstance(records, list)}


def replay(rows, current, workflow, revision, pins, inputs, recorded_policy=None, portfolio="india"):
    if (recorded_policy or {}).get("aggregation") == SCORECARD_MEAN:
        return rows
    outputs = {card: inputs[workflow, revision, card, i] for card, i in (pins or {}).items()
               if (workflow, revision, card, i) in inputs}
    # Older publications can contain a complete card score without its attempt.
    # Only reuse a card whose underlying factor/action mapping still matches.
    for card in current["weights"].keys() - outputs.keys():
        if (current["factors"].get(card) != ((recorded_policy or {}).get("factors") or {}).get(card)
                or (card == "rebalance" and current["actions"] != ((recorded_policy or {}).get("actions") or ACTION_SCORES))):
            continue
        saved = [dict(listing=r["listing"], score=r["scores"][card], coverage="Complete")
                 for r in rows or [] if isinstance(r, dict) and isinstance(r.get("listing"), str)
                 and (r.get("coverage") or {}).get(card) == "Complete"
                 and number((r.get("scores") or {}).get(card), 0, 100) is not None]
        if saved and not current["factors"].get(card):
            outputs[card] = {"rows": saved}
    tables = {card: {r["listing"]: r for r in output["rows"]} for card, output in outputs.items()}
    if (recorded_policy or {}).get("redistribute_unavailable"):
        # Single-listing lookups project only that row; the pinned card keys
        # represent run-wide availability independently of this listing.
        current = {**current, "weights": redistributed_card_weights(current["weights"], outputs)}
    return [dict(listing=r["listing"], **score_listing(r["listing"], portfolio, tables, outputs, current)[0])
            for r in rows or [] if isinstance(r, dict) and isinstance(r.get("listing"), str)]


def replay_signed(listing, detail, current, portfolio="india"):
    """Map saved signed rationale and candle inputs into their corresponding cards."""
    signed = {t["name"]: number(t["score"], -3, 3) for t in detail["terms"]}
    reb = {k: favorable(signed.get(k)) for k in R_WEIGHTS}
    reb["action"] = favorable(current["actions"].get(detail.get("mode_action")))
    tech = {"candles": favorable(signed.get("last-5-candles-trend")),
            "premarket": favorable(signed.get("premarket-trend"))}
    outputs = {}
    for card, terms, default in (("rebalance", reb, R_WEIGHTS), ("technical", tech, T_WEIGHTS)):
        weights = current["factors"].get(card) or default
        score, divisor = weighted(terms, weights)
        outputs[card] = {"rows": [dict(listing=listing, score=score, terms=terms,
                                       coverage="Complete" if divisor == sum(weights.values()) else "Partial")]}
    tables = {card: {listing: output["rows"][0]} for card, output in outputs.items()}
    return dict(listing=listing, **score_listing(listing, portfolio, tables, outputs, current)[0])
