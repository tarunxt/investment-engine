"""Owner- and portfolio-scoped anti-churning policy settings.

The append-only ActivityLog supplies persistence and an audit trail without
rewriting any historical basket. Evidence gates are deliberately not editable.
"""
from dataclasses import asdict
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from .anti_churning import Policy

ACTION = "anti_churning.policy_settings"
DEFAULT = Policy()


class PolicyValues(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    protection_sessions: int = Field(default=DEFAULT.protection_sessions, ge=1, le=30)
    reentry_sessions: int = Field(default=DEFAULT.reentry_sessions, ge=1, le=30)
    decline_points: float = Field(default=DEFAULT.decline_points, gt=0, le=100)
    confirmation_sessions: int = Field(default=DEFAULT.confirmation_sessions, ge=1, le=10)
    retention_buffer: int = Field(default=DEFAULT.retention_buffer, ge=0, le=100)
    replacement_points: float = Field(default=DEFAULT.replacement_points, gt=0, le=100)
    weight_tolerance: float = Field(default=float(DEFAULT.weight_tolerance), gt=0, le=0.10)
    weekly_sell_fraction: float = Field(default=float(DEFAULT.weekly_sell_fraction), gt=0, le=1)
    cash_reserve_fraction: float = Field(default=float(DEFAULT.cash_reserve_fraction), ge=0, le=1)

    def to_policy(self):
        values = self.model_dump()
        for name in ("weight_tolerance", "weekly_sell_fraction", "cash_reserve_fraction"):
            values[name] = Decimal(str(values[name]))
        return Policy(**values)

    @classmethod
    def from_policy(cls, policy):
        return cls(**{key: float(value) if isinstance(value, Decimal) else value
                       for key, value in asdict(policy).items()})


class PolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)
    values: PolicyValues


class PolicyPreview(PolicyUpdate):
    final_id: int = Field(gt=0)
    max_stocks: int = Field(default=25, ge=1, le=100)


class PolicyConflict(ValueError):
    pass


async def read_settings(db, owner, portfolio):
    from sqlalchemy import select
    from app.domains.auth.models import ActivityLog

    latest = await db.scalar(select(ActivityLog).where(
        ActivityLog.user_id == owner, ActivityLog.action == ACTION,
        ActivityLog.resource_type == portfolio,
    ).order_by(ActivityLog.id.desc()).limit(1))
    values = PolicyValues.model_validate_json(latest.details) if latest else PolicyValues()
    return {"revision": latest.id if latest else 0, "values": values.model_dump(),
            "defaults": PolicyValues().model_dump()}


async def save_settings(db, owner, portfolio, body):
    from app.domains.auth.models import ActivityLog
    from .basket_receipts import _lock_owner

    await db.run_sync(_lock_owner, owner)
    current = await read_settings(db, owner, portfolio)
    # A retry of an already committed identical write is harmless (e.g. the
    # connection dropped after commit). Never accept a different stale write.
    if body.values.model_dump() == current["values"]:
        return current
    if body.revision != current["revision"]:
        raise PolicyConflict("Settings changed in another session. Reload before saving.")
    event = ActivityLog(user_id=owner, action=ACTION, resource_type=portfolio,
                        details=body.values.model_dump_json())
    db.add(event)
    await db.flush()
    return {"revision": event.id, "values": body.values.model_dump(),
            "defaults": current["defaults"]}
