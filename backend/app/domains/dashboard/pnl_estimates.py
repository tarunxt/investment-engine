"""Persist US closing gains from price histories the distribution worker already reads."""

from datetime import UTC, datetime, timedelta
from math import fsum, isfinite

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.domains.scorecards.us_market_sessions import session_schedule

from .market_sessions import NEW_YORK
from .models import DashboardUsSessionEstimate
from .us_portfolio_estimate import us_positions


def utc(stamp):
    return stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)


def closing_marks(positions, prices, captured_at, observed_at):
    if not positions or not positions.keys() <= prices.keys():
        return {}
    captured_at = utc(captured_at)
    observed_at = utc(observed_at)
    local = observed_at.astimezone(NEW_YORK)
    schedule = session_schedule(local.date(), 370)
    result = {}
    for (prior, _), (day, close) in zip(schedule, schedule[1:]):
        # Wait for the provider's delayed cash close. Historical closes before
        # the first known positions cannot establish the account's exposure.
        if not captured_at <= close <= observed_at - timedelta(minutes=15):
            continue
        changes = []
        baselines = []
        for listing, quantity in positions.items():
            closes, latest_split = prices[listing]
            if latest_split and (prior < latest_split or captured_at.astimezone(NEW_YORK).date() <= latest_split):
                break
            latest, previous = closes.get(day.isoformat()), closes.get(prior.isoformat())
            if any(type(price) not in (float, int) or not isfinite(price) or price <= 0 for price in (latest, previous)):
                break
            changes.append(quantity * (latest - previous))
            baselines.append(quantity * previous)
        if len(changes) == len(positions):
            total = fsum(changes)
            baseline = fsum(baselines)
            if isfinite(total) and baseline > 0 and isfinite(baseline):
                result[day] = (round(total, 2), 100 * total / baseline)
    return result


def closing_estimates(positions, prices, captured_at, observed_at):
    return {day: pnl for day, (pnl, _) in closing_marks(positions, prices, captured_at, observed_at).items()}


async def save_closing_estimates(db, owner, snapshot, prices, observed_at):
    parsed = us_positions(owner, snapshot)
    if parsed is None:
        return
    estimates = closing_marks(parsed[0], prices, snapshot.captured_at, observed_at)
    if not estimates:
        return
    model = DashboardUsSessionEstimate
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    statement = insert(model).values([
        dict(snapshot_id=snapshot.id, session=day, pnl=pnl, return_pct=percent, observed_at=observed_at)
        for day, (pnl, percent) in estimates.items()
    ])
    await db.execute(statement.on_conflict_do_update(
        index_elements=[model.snapshot_id, model.session],
        set_={"pnl": statement.excluded.pnl, "return_pct": statement.excluded.return_pct,
              "observed_at": statement.excluded.observed_at},
        where=model.observed_at < statement.excluded.observed_at,
    ))
