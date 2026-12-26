from statistics import mean
from math import isclose
from . import investor_profiles as profiles
from .csv_scorecard import CARD as CSV_CARD
from . import rebalance_sizing
from .prompts import CARDS, CATEGORIES
from .rebalance_rules import FACTOR_WEIGHTS, RULES_VERSION
from .run_parameter_coverage import unavailable_by_listing
from .scoring import ACTION_SCORES, R_WEIGHTS, T_WEIGHTS, favorable, weighted, number

DEFAULT_WEIGHTS = dict(zip(CARDS, [98*17/22,98*5/22,1,1]))
FACTORS = {"rebalance": set(R_WEIGHTS), "technical":set(T_WEIGHTS), "threats":set(CATEGORIES), "pairwise":{"pairwise"}}
SCORECARD_MEAN = "scorecard-mean-v1"


def uses_scorecard_mean(portfolio, manifest):
    return manifest.get("strategy") == "og" and (portfolio == "india" or manifest.get("us_og_rule_capture") is True)


def policy(weights, factors, actions=None, *, custom_cards=()):
    if set(weights)!=set(CARDS).union(custom_cards) or any(number(v,0,100) is None for v in weights.values()) or not isclose(sum(weights.values()),100,abs_tol=0.0001):
        raise ValueError("Enter nonnegative scorecard weights totalling 100%")
    for card, group in factors.items():
        if card not in FACTORS or not group or not set(group)<=FACTORS[card] or not any(group.values()) or any(number(v,0,1e6) is None for v in group.values()):
            raise ValueError("Invalid subsection weights")
    actions = ACTION_SCORES if actions is None else actions
    if set(actions)!=set(ACTION_SCORES) or any(number(v,-3,3) is None for v in actions.values()):
        raise ValueError("Invalid consensus action mapping")
    return {"weights":weights,"factors":factors,"actions":actions}


def pin_rebalance_policy(config, outputs):
    output = outputs.get("rebalance", {})
    if ((output.get("rebalance_policy") or {}).get("mode") == "candidate"
            and output.get("rubric_version") == RULES_VERSION):
        return {**config, "rebalance_rubric_version": RULES_VERSION,
                "rebalance_rubric_weights": output.get("rubric_weights", dict(FACTOR_WEIGHTS)),
                "rebalance_sizing_version": rebalance_sizing.VERSION}
    if config.get("aggregation") == SCORECARD_MEAN:
        # OG intentionally does not require the legacy Rebalance card. Pin the
        # existing deterministic allocator to each newly published OG final.
        return {**config, "rebalance_sizing_version": rebalance_sizing.VERSION}
    return config


def technical_uses_legacy(row, output):
    return (output.get("scoring_version") == 3 or bool(row.get("technical_v3"))) and output.get("stage4_method") != "v3"


def technical_stage4_score(row, output):
    """Read the Technical score selected by this output's frozen Stage 4 method."""
    return row.get("legacy_score" if technical_uses_legacy(row, output) else "score")


def usable_card_row(card, row, output, factors=None):
    if card == "technical":
        return technical_stage4_score(row, output) is not None and (
            not factors or not technical_uses_legacy(row, output) or factors.get("candles", 0) > 0
        )
    return row.get("score") is not None or (card == "bottom" and row.get("setup_state") == "no_setup")


def annotate_technical_result(output):
    counts = output.get("technical_counts")
    if counts is not None:
        output["technical_counts"] = {
            **counts,
            "stage4_method": output.get("stage4_method", "legacy"),
            "stage4_scored": sum(technical_stage4_score(row, output) is not None for row in output["rows"]),
        }
    return output


def published_score(card, row, output):
    score = technical_stage4_score(row, output) if card == "technical" else row.get("score")
    return number(score, 0, 100)


def mean_listing(key, tables, attempts):
    scores, coverage = {}, {}
    for card, output in attempts.items():
        row = tables[card].get(key, {})
        score = published_score(card, row, output)
        scores[card] = score
        coverage[card] = ("Complete" if card == "technical" and score is not None and technical_uses_legacy(row, output)
                          else row.get("coverage", "Unassessed"))
    covered = {card: score for card, score in scores.items() if score is not None}
    count = len(covered)
    complete = bool(count) and all(coverage[card] == "Complete" for card in covered)
    return {
        "scores": scores, "coverage": coverage, "aggregation": SCORECARD_MEAN,
        "final": mean(covered.values()) if count else None,
        "available_weight": 100 if count else 0,
        "contributions": {card: score / count if score is not None else None for card, score in scores.items()},
    }, complete


def score_listing(key, market, tables, attempts, config, *, pairwise_replay=None):
    if config.get("aggregation") == SCORECARD_MEAN:
        return mean_listing(key, tables, attempts)
    shared_us_output = market == "us" and any(a.get("shared_method_version") == 1 for a in attempts.values())
    scores,contributions,coverage={}, {}, {}
    for card in config["weights"]:
        data=tables.get(card,{}).get(key,{})
        score=data.get("score")
        status=data.get("coverage","Unassessed")
        terms=dict(data.get("terms",{}))
        factors=config["factors"].get(card)
        frozen_rubric = card == "rebalance" and config.get("rebalance_rubric_version") == RULES_VERSION
        if frozen_rubric:
            # The candidate has a full-denominator, neutral-adjusted score. Its
            # versioned factors supersede the legacy action vote and multipliers.
            factors = None
            if data.get("rubric_version") != RULES_VERSION:
                score, status = None, "Unassessed"
        elif card=="rebalance" and data.get("action"):
            terms["action"]=favorable(config["actions"][data["action"]])
            factors=factors or R_WEIGHTS
        if card == "technical" and data:
            output = attempts[card]
            if technical_uses_legacy(data, output):
                score = technical_stage4_score(data, output)
                status = "Complete" if score is not None else "Unassessed"
                terms = {"candles": score}
            elif output.get("scoring_version") == 3 or data.get("technical_v3"):
                factors = None
        if factors and (card != "threats" or (market != "india" and attempts.get(card, {}).get("assessment_version") != 3) or score is not None):
            score,divisor=weighted(terms,factors)
            if divisor < sum(factors.values()):
                status="Partial"
            elif card=="rebalance" and divisor and factors and attempts.get(card, {}).get("rebalance_version") != 2:
                status="Complete"
        if card=="pairwise" and (attempts.get(card,{}).get("pair_counts") or {}).get("mode")=="balanced":
            status="Balanced trial"
        scores[card]=score
        coverage[card]=status
        contributions[card]=None if score is None else score*config["weights"][card]/100
    final,available=weighted(scores,config["weights"])
    complete=all(not config["weights"][c] or scores[c] is not None and coverage[c]=="Complete" for c in config["weights"])
    profile_details = {}
    if config.get("formula_version") == profiles.VERSION:
        data = {k: tables.get(k, {}).get(key, {}) for k in scores}
        final, available, details = profiles.adjusted_score(
            config["weights"], scores, coverage, data, config["factors"], redistribute_missing=shared_us_output,
            rebalance_rubric=config.get("rebalance_rubric_version"), pairwise_replay=pairwise_replay,
        )
        contributions = {k: d["points"] if d["effective"] else None for k, d in details.items()}
        complete = all(config["weights"].get(k, 0) > 0 and coverage.get(k) == "Complete"
                       and (k != "rebalance" or data[k].get("coverage") == "Complete") and details[k]["evidence"] == 1 for k in profiles.CORE)
        if set(k for k, w in config["weights"].items() if w > 0) == {CSV_CARD}:
            complete = coverage.get(CSV_CARD) == "Complete"
        profile_details = {"score_details": details, "formula_version": profiles.VERSION,
                           "investor_profile": config.get("investor_profile")}
    return {"scores": scores, "coverage": coverage, "contributions": contributions, "final": final,
            "available_weight": available, **profile_details}, complete


def available_card_weights(config, attempts):
    """Reassign configured weights to the saved outputs that contain evidence."""
    weights = config["weights"]
    if config.get("aggregation") == SCORECARD_MEAN:
        covered = [card for card, output in attempts.items()
                   if any(published_score(card, row, output) is not None for row in output.get("rows", ()))]
        return {**dict.fromkeys(weights, 0), **dict.fromkeys(covered, 100 / len(covered) if covered else 0)}
    available = {
        card for card, weight in weights.items() if weight > 0 and card in attempts and any(
            usable_card_row(card, row, attempts[card], config.get("factors", {}).get(card))
            for row in attempts[card].get("rows", ())
        )
    }
    return redistributed_card_weights(weights, available)


def redistributed_card_weights(weights, available):
    adjusted = profiles.remaining_weights(weights, {
        card for card, weight in weights.items() if not weight or card not in available
    })
    return {**dict.fromkeys(weights, 0), **adjusted}


def calculate_final(manifest, attempts, config, *, pairwise_replay=None):
    scorecard_mean = config.get("aggregation") == SCORECARD_MEAN
    if config.get("redistribute_unavailable") and not scorecard_mean:
        config = {**config, "weights": available_card_weights(config, attempts)}
    tables={card:{r["listing"]:r for r in output["rows"]} for card,output in attempts.items()}
    deterministic_sizes = config.get("rebalance_sizing_version") == rebalance_sizing.VERSION
    unavailable = unavailable_by_listing(manifest)
    rows=[]
    for stock in manifest["stocks"]:
        key=stock["listing"]
        replay = pairwise_replay.get(key) if pairwise_replay is not None else None
        scored, complete = score_listing(key, manifest.get("market"), tables, attempts, config, pairwise_replay=replay)
        input_issue = unavailable.get(key)
        if input_issue:
            complete = False
        final = scored["final"]
        signed=6*final/100-3 if final is not None else None
        position=stock["settled"]
        position_known = position is not None and (not deterministic_sizes or stock.get("units") is not None)
        action=None if signed is None or not position_known else ("Add more" if stock["units"] else "Buy New") if signed>=1 else "Hold" if signed>=-1 else "Trim" if signed>=-2 else "Sell All"
        rebal=tables.get("rebalance",{}).get(key,{})
        buys=[] if deterministic_sizes else [n for r in rebal.get("sizing_rows",rebal.get("raw_rows",[])) if (n:=number(r.get("Units Change"),0,1e15)) is not None and n>0]
        units=0 if action == "Hold" else None
        if not deterministic_sizes:
            units=position if action=="Sell All" else position/2 if action=="Trim" else mean(buys) if action in ("Add more","Buy New") and buys else units
        tech=tables.get("technical",{}).get(key,{})
        technical_used = scored["scores"].get("technical") is not None if scorecard_mean else config["weights"]["technical"] > 0
        using_candidate = attempts.get("technical", {}).get("stage4_method") == "v3" and technical_used
        alias=tech.get("technical_v3",{}).get("canonical_listing")
        duplicate=using_candidate and alias and alias!=key and alias in tables.get("technical",{})
        constrained=using_candidate and (duplicate or tech.get("coverage")!="Complete" or bool(tech.get("technical_v3",{}).get("flags")))
        if constrained:
            action=units=None
        sizing_blocked = not deterministic_sizes and attempts.get("rebalance",{}).get("rebalance_version")==2 and action in ("Buy New","Add more") and not buys
        eligibility = (f"Technical alias already represented by {alias}" if duplicate else "Technical evidence incomplete or execution constrained" if constrained else "Incomplete positive-weight scores" if not complete else "Position unavailable" if not position_known
                       else "No position to sell" if action in ("Trim","Sell All") and position == 0
                       else "Rebalance buy sizing unavailable" if sizing_blocked else "Hold" if action == "Hold" else "Suggested quantity unavailable" if not deterministic_sizes and (units is None or units<=0)
                       else rebalance_sizing.ORDER_CHECKS)
        if scorecard_mean or "score_details" in scored:
            sources = {s.split(":", 1)[0] for s in stock.get("screener_runs", [])}
            is_us = manifest.get("market") == "us"
            reversal_entry = (action == "Buy New" and bool(sources) and sources <= {"bottom", "bottom-bulk"} and not stock.get("sources")
                              and (not is_us or "bottom" in tables))
            qualified = "Confirmed breakout" if is_us and attempts.get("bottom", {}).get("bottom_version") != 2 else "Qualified"
            bottom = tables.get("bottom", {}).get(key, {})
            entry_state = bottom.get("entry_state")
            bottom_eligible = (entry_state == "qualified" if entry_state is not None
                               else bottom.get("output", {}).get("Reason") == qualified)
            if reversal_entry and not bottom_eligible:
                eligibility = "Reversal entry needs a qualified support setup and breakout"
            if not complete or eligibility == "Reversal entry needs a qualified support setup and breakout":
                action = units = None
            if not complete and eligibility == "Incomplete positive-weight scores":
                eligibility = "Incomplete scorecard evidence" if scorecard_mean else "Incomplete core scorecard evidence"
        if input_issue:
            action = units = None
            eligibility = "Missing Stage 3 inputs: " + ", ".join(input_issue["missing"])
        if manifest.get("market") == "us" and manifest.get("holdings_reconciliation") == "valuation_only_partial":
            from app.domains.indmoney_us.snapshot_validation import RESEARCH_ONLY_REASON

            action = units = None
            eligibility = RESEARCH_ONLY_REASON
        rows.append({**stock, **scored,"trade_eligible":eligibility==rebalance_sizing.ORDER_CHECKS,
                     **({"technical_method":attempts["technical"].get("stage4_method","legacy"),"technical_range":tech["technical_v3"].get("range")} if tech.get("technical_v3") else {}),
                     "signed":signed,"action":action,"suggested_units":units,"sizing_reason":eligibility,"status":"Complete" if complete else "Provisional" if final is not None else "Unassessed"})
    rows.sort(key=lambda r:(r["status"]!="Complete", r["final"] is None, -(r["final"] or 0), r["listing"]))
    if deterministic_sizes:
        rebalance_sizing.apply_sizing(manifest, rows, tables, og=scorecard_mean,
                                      pending=bool(config.get("sizing_pending_cards")))
    from .us_merge_identity import BLOCKER, holding_blocked

    if holding_blocked(manifest):
        for row in rows:
            row.update(action=None, suggested_units=None, trade_eligible=False, sizing_reason=BLOCKER,
                       status="Provisional" if row["final"] is not None else "Unassessed")
            if row.get("sizing_plan"):
                row["sizing_plan"].update(reason=BLOCKER, gross_amount=None, fee_buffer=None)
    if manifest.get("analysis_only"):
        from .degraded_stage2_policy import fence_rows

        fence_rows(rows)
    ranks={}
    for row in rows:
        status=row["status"]
        ranks[status]=ranks.get(status,0)+1
        row["rank"]=ranks[status] if row["final"] is not None else None
    return rows


def compare_rebalance_sizing(manifest, outputs, config):
    """Project review-only quantities from recorded shadow rows and the same inputs."""
    rebal = outputs.get("rebalance", {})
    if rebal.get("rubric_shadow_version") != RULES_VERSION or (
            config.get("aggregation") != SCORECARD_MEAN and not config["weights"].get("rebalance")):
        return None
    projected = [{"listing": row["listing"], **row["rubric_shadow"]}
                 for row in rebal["rows"] if row.get("rubric_shadow")]
    if len(projected) != len(rebal["rows"]) or not projected:
        return None
    shadow = {**outputs, "rebalance": {**rebal, "rows": projected, "rubric_version": RULES_VERSION,
                                      "rebalance_policy": {"mode": "candidate"}}}
    rows = calculate_final(manifest, shadow, pin_rebalance_policy(config, shadow))
    return {"review_only": True, "version": rebalance_sizing.VERSION,
            "rows": [{key: row[key] for key in ("listing", "final", "status", "action", "suggested_units",
                                               "sizing_reason", "sizing_plan")} for row in rows]}


def compare_formula(rows, outputs, previous):
    """Evaluate the previous base divisor and signed multipliers on the same slot means."""
    from app.domains.runs.final_score_math import weighted_score, normalize_action, ACTION_HEADER, ACTION_VALUES
    from app.domains.runs.supplemental_scores import blend_actionable_score
    groups = {card: {row["listing"]:row for row in attempt["rows"]} for card,attempt in outputs.items()}
    comparisons = []
    for row in rows:
        key = row["listing"]
        reb = groups.get("rebalance",{}).get(key,{})
        tech = groups.get("technical",{}).get(key,{})
        terms = dict(reb.get("signed_terms",{}))
        terms["mean-mode-action"] = previous.actionScores.get(reb.get("action"))
        terms["last-5-candles-trend"] = tech.get("signed_terms",{}).get("candles")
        terms["premarket-trend"] = tech.get("signed_terms",{}).get("premarket")
        terms.pop("action",None)
        factors = [{"id":name,"score":float(terms[name]) if terms.get(name) is not None else None,
                    "multiplier":float(weight)} for name,weight in previous.detailedRationaleMultipliers.items()
                   if name != "technical-scan-confidence" and (tech or name not in ("last-5-candles-trend","premarket-trend"))]
        signed, divisor = weighted_score(factors,float(previous.detailedRationaleDenominator) if previous.detailedRationaleDenominator else None)
        if signed is None:
            votes = [ACTION_VALUES[a] for r in reb.get("raw_rows",[]) if (a:=normalize_action(r.get(ACTION_HEADER))) in ACTION_VALUES]
            signed = mean(votes) if votes else None
        original = blend_actionable_score(max(-3,min(3,signed)),groups.get("pairwise",{}).get(key,{}).get("score"),
                                          groups.get("threats",{}).get(key,{}).get("score")) if signed is not None else None
        comparisons.append({"Listing":key,"Previous formula /100":favorable(original),"Previous divisor":divisor,
                            "Selected weights /100":row["final"],"Coverage":row["status"]})
    return comparisons
