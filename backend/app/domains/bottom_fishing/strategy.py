"""Version 1 deterministic NSE cash-equity paper strategy, all timestamps IST."""
from math import floor, isfinite
from statistics import median

WEIGHTS = dict(bounce=20, proximity=15, strength=15, recovery=10, roce=12, sales=10, profit=10, leverage=8)
# Estimated charges + slippage on each side for the simulation.
COST = 0.002
FINANCIAL_FACTORS = {"roce": "ROCE", "sales": "quarterly sales growth",
                     "profit": "quarterly profit growth", "leverage": "debt/equity"}


def finite(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False


def clamp(value):
    return max(0.0, min(1.0, value)) if finite(value) else 0.0


def breakout_levels(bars, tick):
    highs = [bar["high"] for bar in bars[-3:]]
    return dict(breakout=round(max(highs) + tick, 6), breakout_highs=highs, tick=tick)


def support_metrics(bars):
    low = min(b["low"] for b in bars)
    high = max(b["high"] for b in bars)
    width = high - low
    turnover = median(b["close"] * (b["volume"] or 0) for b in bars)
    touches = [i for i, b in enumerate(bars) if b["low"] <= low + .1 * width]
    pairs = [(max(b["high"] for b in bars[i+1:j]), i, j)
             for i in touches for j in touches if j-i >= 5]
    return low, high, turnover, max(pairs, default=None)


def support(bars, tick, metrics=None):
    if len(bars) != 20 or not tick or tick <= 0:
        return None
    low, high, turnover, pair = metrics or support_metrics(bars)
    width = high - low
    if width <= 0 or turnover < 10_000_000 or pair is None:
        return None
    peak, i, j = pair
    if peak < low + .4 * width:
        return None
    return dict(low=low, high=high, width=width, bounce=(peak-low)/width,
                touches=[bars[k]["as_of"][:10] for k in (i,j)], turnover=turnover,
                **breakout_levels(bars, tick), previous=bars[-1]["close"], stop=low-.1*width, target=high-.1*width)


def fundamental_factors(facts, weights=WEIGHTS):
    facts = facts if isinstance(facts, dict) else {}
    factors = {}
    missing = []
    for field, label in FINANCIAL_FACTORS.items():
        if not weights[field]:
            continue
        value = facts.get(field)
        if not finite(value) or (field == "leverage" and value < 0):
            missing.append(label)
        else:
            factors[field] = 1-value/2 if field == "leverage" else value/25
    return factors, missing


def evaluate(setup, price, previous, benchmark_return, facts, weights, *, benchmark_name="NIFTYBEES"):
    """Score the same eight factors in either market."""
    low, width = setup.get("low"), setup.get("width")
    stop, target, tick, breakout = (setup.get(key) for key in ("stop", "target", "tick", "breakout"))
    if not all(finite(v) and v > 0 for v in (price, low, width, stop, target, tick, breakout)) or stop >= target:
        return {"reason": "Missing valid support levels or price", "reason_code": "invalid_support_geometry"}
    previous = previous if finite(previous) and previous > 0 else None
    risk = price*(1+COST) - stop*(1-COST)
    reward = target*(1-COST) - price*(1+COST)
    maximum = (target + 2*stop)*(1-COST)/(3*(1+COST))
    ticks = maximum/tick
    if not all(finite(value) for value in (risk, reward, ticks)):
        return {"reason": "Missing valid support levels or price", "reason_code": "invalid_support_geometry"}
    ratio = reward/risk if risk > 0 else None
    result = dict(price=price, stop=stop, target=target, breakout=breakout, previous_close=previous,
                  max_buy=round(floor(ticks)*tick, 6), risk=risk,
                  rr=round(ratio, 4) if finite(ratio) else None)
    if setup.get("invalid") or price < low:
        return dict(result, reason="Support broken", reason_code="support_broken")
    factors = {"bounce": setup.get("bounce")}
    discovery = setup.get("discovery")
    if finite(discovery) and discovery > 0 and .15 * width > 0:
        factors.update(proximity=1-(discovery-low)/(.15*width), recovery=(price-discovery)/(.25*width))
    prior = setup.get("previous")
    if weights["strength"] and finite(benchmark_return) and finite(prior) and prior > 0:
        factors["strength"] = .5+((price/prior-1)-benchmark_return)/.04
    labels = {"bounce": "support bounce", "proximity": "discovery price", "recovery": "recovery price",
              "strength": f"{benchmark_name} return or comparable prior close"}
    missing = [label for key, label in labels.items() if weights[key] and not finite(factors.get(key))]
    if isinstance(facts, dict):
        facts = {key: value for key, value in facts.items() if key not in FINANCIAL_FACTORS or finite(value)}
    else:
        facts = None
    financial, missing_financials = fundamental_factors(facts, weights)
    factors.update(financial)
    missing.extend(missing_financials)
    points = {k: 0.0 if not weight else round(clamp(factors[k])*weight, 4)
              for k, weight in weights.items() if not weight or finite(factors.get(k))}
    if missing:
        reason = "Missing " + ", ".join(missing)
        if missing_financials and facts and facts.get("error"):
            reason += " · " + facts["error"]
        return dict(result, points=points, financials=facts, reason=reason, reason_code="missing_score_evidence")
    score = round(sum(points.values()), 2)
    if score < 70:
        reason, code = "Score below 70", "below_threshold"
    elif previous is None or not previous < setup["breakout"] <= price:
        reason, code = "Waiting for fresh breakout", "awaiting_breakout"
    elif risk <= 0 or price > result["max_buy"]:
        reason, code = "Reward/risk below 2 after costs", "insufficient_reward_risk"
    else:
        reason, code = "Qualified", "qualified"
    return dict(result, score=score, points=points, reason=reason, reason_code=code, financials=facts)


def quantity(capital, positions, pending, price, risk, realized=0, *, evidence=None):
    exposure = [*positions.values(), *pending.values()]
    reserved = sum(p["qty"]*p["risk"] for p in exposure)
    cash = capital + realized - sum(p["qty"]*p["price"]*(1+COST) for p in exposure)
    if risk <= 0 or price <= 0:
        return 0
    limits = dict(order_cap=10_000/price, cash_cap=cash/(price*(1+COST)),
                  trade_risk_cap=capital*.005/risk, portfolio_risk_cap=(capital*.015-reserved)/risk)
    if evidence is not None:
        evidence.update(capital=capital, cash=cash, reserved_risk=reserved, **limits)
    return max(0, floor(min(limits.values())))


def exit_fill(position, bar, time_exit):
    if bar["low"] <= position["stop"]:
        return min(bar["open"], position["stop"]), "Stop"
    if bar["high"] >= position["target"]:
        return position["target"], "Target"
    if time_exit:
        return bar["close"], "Session 15"
    return None
