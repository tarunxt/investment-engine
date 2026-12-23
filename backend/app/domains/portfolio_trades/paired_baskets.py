"""Prospective raw and guarded OG basket receipts."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal, ROUND_DOWN
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.domains.scorecards import storage
from app.domains.zerodha.audit import ZerodhaAuditLog

from .anti_churning import POLICY_VERSION, Policy
from .anti_churning_settings import PolicyValues, read_settings
from .anti_churning_service import CALIBRATION_THRESHOLDS, review
from .basket_receipts import _events, _lock_owner, _market, _utc
from .imports import MARKET_TIME, VENUES
from .schemas import PositiveDecimal

PAIR = "portfolio_paired_og_basket"
MAX_DECISION_AGE = timedelta(hours=36)
MAX_REVIEW_AGE = timedelta(minutes=5)
ZERO = Decimal(0)
Units = Annotated[Decimal, Field(ge=0, max_digits=24, decimal_places=8)]


class BasketLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    listing: str = Field(pattern=r"^(NSE|BSE|NASDAQ|NYSE|NYSEARCA|NYSEAMERICAN|US):[A-Z0-9&._-]{1,64}$")
    raw_action: Literal["Buy New", "Add more", "Trim", "Sell All", "Hold"] | None
    raw_units: Units | None
    guarded_units: Units
    weight_difference: Decimal | None = Field(ge=-2, le=2, max_digits=18, decimal_places=12)
    price: PositiveDecimal | None
    price_at: AwareDatetime | None
    # The verified quote adapters include venue, freshness and receipt time
    # in this label even when trading is closed.
    price_source: str | None = Field(max_length=512)

    @model_validator(mode="after")
    def price_evidence(self):
        if len({self.price is not None, self.price_at is not None, bool(self.price_source)}) != 1:
            raise ValueError("Include the quote price, source and timestamp together")
        if self.guarded_units and (self.raw_units is None or self.guarded_units > self.raw_units):
            raise ValueError("Guarded quantity exceeds the raw proposal")
        return self


class BasketCapture(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sequence: int = Field(gt=0)
    final_id: int = Field(gt=0)
    revision_id: int = Field(gt=0)
    snapshot_id: int = Field(gt=0)
    checked_at: AwareDatetime
    assets: PositiveDecimal
    cash: Decimal = Field(ge=0, max_digits=24, decimal_places=8)
    maximum_stocks: int = Field(ge=1, le=100)
    policy_revision: int | None = Field(default=None, ge=0)
    score_days: int = Field(ge=1, le=365)
    reserve_pct: Decimal = Field(ge=0, le=100)
    max_weight_pct: Decimal = Field(gt=0, le=100)
    rows: list[BasketLine] = Field(min_length=1, max_length=500)


def side(action):
    if action in {"Add more", "Buy New"}:
        return "BUY"
    if action in {"Sell All", "Trim"}:
        return "SELL"
    return None


def quote_available(item, market, now):
    prefix = "Upstox " if market == "india" else "US vendor Alpaca"
    return (item.price is not None and item.price_source.startswith(prefix) and
            now - timedelta(days=7) <= item.price_at <= now + timedelta(seconds=1))


def pair_query(db, owner, portfolio):
    return _events(db, owner, portfolio, PAIR)


def existing_pair(db, owner, portfolio, final_id):
    return db.scalar(pair_query(db, owner, portfolio).where(
        ZerodhaAuditLog.details["final_id"].as_integer() == final_id).order_by(ZerodhaAuditLog.id).limit(1))


def shadow_quantity(item, checked, market, tolerance=Policy().weight_tolerance):
    if not checked or not item.price or not item.raw_units or item.weight_difference is None:
        return ZERO
    if abs(item.weight_difference) < tolerance or side(item.raw_action) != "SELL":
        return ZERO
    if checked["decision"] not in {"Trim", "Sell All"}:
        return ZERO
    precision = Decimal(1) if market == "india" else Decimal("0.00000001")
    return min(item.raw_units, Decimal(checked["max_sell_quantity"])).quantize(precision, rounding=ROUND_DOWN)


def freeze_lines(body, checked, market, now):
    policy = PolicyValues.model_validate(checked.get("policy_settings") or {}).to_policy()
    outcomes = []
    for item in body.rows:
        if item.listing.partition(":")[0] not in VENUES[market]:
            raise ValueError("Captured listings must belong to the requested market")
        active = checked["rows"].get(item.listing)
        if active is None:
            # Keep missing guard rows visible in the captured pair.
            active = {"decision": "Manual Review", "reason": "Listing unavailable in guard review",
                      "max_sell_quantity": "0", "chart_session": None}
        direction = side(item.raw_action)
        quote = quote_available(item, market, now)
        if item.guarded_units and (not direction or
                direction != side(active["decision"]) or
                direction == "SELL" and item.guarded_units > Decimal(active["max_sell_quantity"]) or
                direction == "BUY" and item.price is not None and item.guarded_units * item.price > Decimal(active["max_buy_amount"])):
            raise ValueError("The basket changed during capture. Refresh the guard and retry")
        guarded = {str(policy.protection_sessions): str(item.guarded_units)}
        for n, shadow in checked["shadow_rows"].items():
            units = (shadow_quantity(item, shadow.get(item.listing), market, policy.weight_tolerance) if direction == "SELL" and quote
                     else item.guarded_units)
            guarded[str(n)] = str(units)
        outcomes.append({**item.model_dump(mode="json"), "side": direction, "guarded": guarded, "price_verified": quote,
                         "decision": active["decision"], "reason": active["reason"], "chart_session": active["chart_session"]})
    return outcomes


async def capture_pair(db, owner, portfolio, body):
    from .exit_replay import PAIR as EXIT_PAIR, existing, freeze_exit_pair

    previous = await db.run_sync(existing_pair, owner, portfolio, body.final_id)
    exit_pair = await db.run_sync(existing, owner, portfolio, body.policy_revision or 0, body.final_id)
    if previous and exit_pair:
        return previous
    now = datetime.now(UTC)
    if not now - MAX_REVIEW_AGE <= body.checked_at <= now + timedelta(seconds=1):
        raise ValueError("Refresh the basket review before capturing the pair")
    final = await storage.latest_final(db, owner, portfolio)
    if (not final or final.id != body.final_id or final.row.status != "completed" or
            not isinstance(final.result_json, dict) or final.result_json.get("pending_cards") or
            final.result_json.get("revision_id") != body.revision_id):
        raise ValueError("Only the latest completed OG final can enter the holdout")
    workflow = await db.get(storage.Workflow, final.row.workflow_id)
    if workflow.sequence != body.sequence or _utc(final.row.created_at) < now - MAX_DECISION_AGE:
        raise ValueError("This final is too old for a prospective basket capture")
    revision = await storage.lookup(db, owner, portfolio, "revision", body.revision_id)
    if not revision or revision.manifest.get("strategy") != "og":
        raise ValueError("Only an owned OG input can enter the holdout")
    keys = {item.listing for item in body.rows}
    if len(keys) != len(body.rows):
        raise ValueError("Each basket listing may appear only once")
    result = await review(db, owner, portfolio, body.final_id, now=body.checked_at, max_stocks=body.maximum_stocks, calibration=True)
    if (body.policy_revision or 0) != (result.get("policy_revision") or 0):
        raise ValueError("Anti-churning settings changed. Refresh the basket before capture")
    if result["snapshot_id"] != body.snapshot_id:
        raise ValueError("Raw and guarded baskets require the same current broker snapshot")
    market = _market(portfolio)
    # A projected execution alias is admissible only when the server joined it
    # to the current review. All other listings must come from the pinned final.
    frozen = {item["listing"] for item in final.result_json.get("rows", []) if item.get("listing")}
    if not keys <= frozen | result["rows"].keys():
        raise ValueError("Basket contains listings outside its saved final and broker review")
    outcomes = freeze_lines(body, result, market, now)
    exit_evidence = freeze_exit_pair(result, outcomes, revision.manifest, portfolio, now)
    await db.run_sync(_lock_owner, owner)
    # A settings edit and a basket capture share this owner lock. The
    # production study must never combine different setting revisions.
    if (await read_settings(db, owner, portfolio))["revision"] != (body.policy_revision or 0):
        raise ValueError("Anti-churning settings changed. Refresh the basket before capture")
    exit_pair = await db.run_sync(existing, owner, portfolio, body.policy_revision or 0, body.final_id)
    if not exit_pair:
        db.add(ZerodhaAuditLog(user_id=owner, action=EXIT_PAIR, created_at=now, details=exit_evidence))
        await db.flush()
    previous = await db.run_sync(existing_pair, owner, portfolio, body.final_id)
    if previous:
        return previous
    entry = ZerodhaAuditLog(user_id=owner, action=PAIR, created_at=now, details={
        **body.model_dump(mode="json", exclude={"rows"}), "version": 1, "portfolio": portfolio,
        "policy": POLICY_VERSION, "policy_settings": result["policy_settings"],
        "policy_revision": result["policy_revision"],
        "thresholds": sorted(set(CALIBRATION_THRESHOLDS) | {result["policy_settings"]["protection_sessions"]}),
        "decision_day": now.astimezone(MARKET_TIME[market]).date().isoformat(),
        "snapshot_at": result["snapshot_at"], "snapshot_issue": result["snapshot_issue"],
        "rows": outcomes,
    })
    db.add(entry)
    await db.flush()
    return entry


def pair_summary(entry):
    data = entry.details
    return {"id": entry.id, "sequence": data["sequence"], "final_id": data["final_id"], "snapshot_id": data["snapshot_id"],
            "captured_at": _utc(entry.created_at), "snapshot_issue": data["snapshot_issue"],
            "raw_trades": sum(bool(item["side"] and item["raw_units"] and Decimal(item["raw_units"])) for item in data["rows"]),
            "guarded_trades": sum(bool(Decimal(item["guarded_units"])) for item in data["rows"])}
