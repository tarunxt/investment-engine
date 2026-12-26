"""Exchange-verified ISIN transitions for India Tight Base price history."""

from dataclasses import dataclass

from . import market_archive


@dataclass(frozen=True)
class Split:
    previous_isin: str
    new_isin: str
    effective: str
    multiplier: float
    sources: tuple[str, ...]

    def isin_on(self, day):
        return self.previous_isin if day < self.effective else self.new_isin

    def adjust_ledger(self, ledger):
        # Prefer the exchange's verified face values for this specific split.
        actions = [event for event in ledger["actions"] if not (
            event["date"] == self.effective
            and any(kind in event.get("kind", "").lower() for kind in ("split", "sub-division", "subdivision"))
        )]
        actions.append({"date": self.effective, "kind": "split", "multiplier": self.multiplier})
        return {"actions": sorted(actions, key=lambda event: event["date"]),
                "sources": list(dict.fromkeys([*ledger["sources"], *self.sources]))}


SPLITS = {
    # NSE Clearing identifies the old ISIN and 5:1 split; the issuer's NSE
    # filing includes depository confirmations of the new ISIN/effective date.
    "NSE:KAPSTON": Split(
        "INE542Z01028", "INE542Z01036", "2026-12-10", 5,
        ("https://nsearchives.nseindia.com/content/circulars/CMPT77842.pdf",
         "https://nsearchives.nseindia.com/corporate/KAPSTON_08122026115209_KSLISINACTIVATION_FINAL.pdf"),
    ),
    "NSE:KMEW": Split(
        "INE0CJD01029", "INE0CJD01037", "2026-11-06", 5,
        ("https://www.msei.in/SX-Content/Circulars/2026/November/Circular-20044.pdf",),
    ),
    "NSE:MBAPL": Split(
        "INE900L01010", "INE900L01028", "2026-07-03", 5,
        ("https://www.nseindia.in/get-quote/equity/MBAPL/Madhya-Bharat-Agro-Products-Ltd",
         "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_GOVERNANCE_158543_18052026160919_iXBRL_WEB.html",
         "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_174257_14072026110234_iXBRL_WEB.html"),
    ),
}


def split_transitions(identities, schedule):
    if not schedule:
        return {}
    start, end = next(iter(schedule)), next(reversed(schedule))
    return {listing: split for listing, split in SPLITS.items()
            if identities.get(listing) == split.new_isin and start < split.effective <= end}


async def read_bars(db, identities, schedule, observed, splits):
    current = await market_archive.read_bars(db, "india", identities, schedule, observed)
    if not splits:
        return current
    prior = await market_archive.read_bars(db, "india", {key: split.previous_isin for key, split in splits.items()},
                                          schedule, observed)
    for key, split in splits.items():
        current[key] = {day: row for day, row in current.get(key, {}).items() if day >= split.effective}
        current[key].update({day: row for day, row in prior.get(key, {}).items() if day < split.effective})
    return current
