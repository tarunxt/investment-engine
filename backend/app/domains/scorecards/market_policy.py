"""Roll out each common scorecard independently on US workflows."""
import os
from dataclasses import dataclass

CARDS = frozenset(("threats", "technical", "pairwise", "bottom", "rebalance"))


def compact_technical_legacy():
    """Preserve the incumbent until compact-grading parity is established."""
    return os.getenv("CREDX_TECHNICAL_COMPACT_LEGACY", "false").strip().lower() in {"1", "true"}


def us_technical_for_final():
    return os.getenv("CREDX_US_TECHNICAL_STAGE4", "true").strip().lower() in {"1", "true"}


def india_technical_for_final():
    return os.getenv("CREDX_INDIA_TECHNICAL_STAGE4", "true").strip().lower() in {"1", "true"}


def shared_us(card):
    enabled = os.getenv("CREDX_US_SHARED_SCORECARDS", "threats,technical,pairwise,bottom,rebalance").split(",")
    return card in CARDS and card in {value.strip() for value in enabled}


@dataclass(frozen=True)
class ThreatStage4Policy:
    consume: bool = True
    shadow_review: bool = False
    enforce_carry: bool = False
    carry_hours: int = 168


def threat_stage4(portfolio, owner):
    def enabled(name, default=""):
        markets = {value.strip() for value in os.getenv(name, default).split(",")}
        return portfolio in markets

    accounts = {value.strip() for value in os.getenv("CREDX_THREATS_STAGE4_ACCOUNTS", "*").split(",")}
    try:
        hours = min(720, max(0, int(os.getenv("CREDX_THREATS_CARRY_HOURS", "168"))))
    except ValueError:
        hours = 168
    return ThreatStage4Policy(
        consume=enabled("CREDX_THREATS_STAGE4_MARKETS", "india,indmoney_us")
        and ("*" in accounts or str(owner) in accounts),
        shadow_review=enabled("CREDX_THREATS_SHADOW_REVIEW_MARKETS"),
        enforce_carry=enabled("CREDX_THREATS_STRICT_CARRY_MARKETS"),
        carry_hours=hours,
    )
