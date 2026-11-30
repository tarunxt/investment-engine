"""Roll out each common scorecard independently on US workflows."""
import os

CARDS = frozenset(("threats", "technical", "pairwise", "bottom", "rebalance"))


def shared_us(card):
    enabled = os.getenv("CREDX_US_SHARED_SCORECARDS", "threats").split(",")
    return card in CARDS and card in {value.strip() for value in enabled}
