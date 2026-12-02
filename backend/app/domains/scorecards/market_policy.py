"""Roll out each common scorecard independently on US workflows."""
import os

CARDS = frozenset(("threats", "technical", "pairwise", "bottom", "rebalance"))


def compact_technical_legacy():
    """Preserve the incumbent until compact-grading parity is established."""
    return os.getenv("CREDX_TECHNICAL_COMPACT_LEGACY", "false").strip().lower() in {"1", "true"}


def us_technical_for_final():
    return os.getenv("CREDX_US_TECHNICAL_STAGE4", "true").strip().lower() in {"1", "true"}


def shared_us(card):
    enabled = os.getenv("CREDX_US_SHARED_SCORECARDS", "threats,technical,pairwise,bottom,rebalance").split(",")
    return card in CARDS and card in {value.strip() for value in enabled}
