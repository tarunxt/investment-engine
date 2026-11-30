"""Roll out each common scorecard independently on US workflows."""
import os

CARDS = frozenset(("threats", "technical", "pairwise", "bottom", "rebalance"))


def us_technical_for_final():
    return os.getenv("CREDX_US_TECHNICAL_STAGE4", "true").strip().lower() in {"1", "true"}


def shared_us(card):
    enabled = os.getenv("CREDX_US_SHARED_SCORECARDS", "threats,technical,pairwise,bottom,rebalance").split(",")
    return card in CARDS and card in {value.strip() for value in enabled}
