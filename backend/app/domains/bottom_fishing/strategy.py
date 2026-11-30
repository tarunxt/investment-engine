"""Version 1 deterministic NSE cash-equity paper strategy, all timestamps IST."""
from math import floor
from statistics import median

WEIGHTS = dict(bounce=20, proximity=15, strength=15, recovery=10, roce=12, sales=10, profit=10, leverage=8)
# Estimated charges + slippage on each side for the simulation.
COST = 0.002


def clamp(value):
    return max(0.0, min(1.0, value))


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


def fundamental_factors(facts):
    factors = {}
    missing = []
    for field, label in (("roce", "ROCE"), ("sales", "quarterly sales growth"),
                         ("profit", "quarterly profit growth"), ("leverage", "debt/equity")):
        value = (facts or {}).get(field)
        if value is None:
            missing.append(label)
        else:
            factors[field] = 1-value/2 if field == "leverage" else value/25
    return factors, missing


def evaluate(setup, price, previous, benchmark_return, facts, weights, *, benchmark_name="NIFTYBEES"):
    """Score the same eight factors in either market."""
    low, width = setup["low"], setup["width"]
    risk = price*(1+COST) - setup["stop"]*(1-COST)
    reward = setup["target"]*(1-COST) - price*(1+COST)
    maximum = (setup["target"] + 2*setup["stop"])*(1-COST)/(3*(1+COST))
    result = dict(price=price, stop=setup["stop"], target=setup["target"], breakout=setup["breakout"], previous_close=previous,
                  max_buy=round(floor(maximum/setup["tick"])*setup["tick"], 6), risk=risk,
                  rr=round(reward/risk, 4) if risk > 0 else None)
    if setup.get("invalid"):
        return dict(result, reason="Support broken")
    factors = dict(bounce=setup["bounce"], proximity=1-(setup["discovery"]-low)/(.15*width),
                   recovery=(price-setup["discovery"])/(.25*width))
    missing = []
    if benchmark_return is None:
        missing.append(f"{benchmark_name} return")
    else:
        factors["strength"] = .5+((price/setup["previous"]-1)-benchmark_return)/.04
    financial, missing_financials = fundamental_factors(facts)
    factors.update(financial)
    missing.extend(missing_financials)
    points = {k:round(clamp(v)*weights[k], 4) for k,v in factors.items()}
    if missing:
        reason = "Missing " + ", ".join(missing)
        if missing_financials and facts and facts.get("error"):
            reason += " · " + facts["error"]
        return dict(result, points=points, financials=facts, reason=reason)
    score = round(sum(points.values()), 2)
    if score < 70:
        reason = "Score below 70"
    elif previous is None or not previous < setup["breakout"] <= price:
        reason = "Waiting for fresh breakout"
    elif risk <= 0 or price > result["max_buy"]:
        reason = "Reward/risk below 2 after costs"
    else:
        reason = "Qualified"
    return dict(result, score=score, points=points, reason=reason, financials=facts)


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
