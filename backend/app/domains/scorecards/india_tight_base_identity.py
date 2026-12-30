"""Verified ISIN transitions and exchange action terms for India chart history."""

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite

from . import market_archive


@dataclass(frozen=True)
class Split:
    previous_isin: str
    new_isin: str
    effective: str
    multiplier: float
    sources: tuple[str, ...]
    earlier: tuple["Split", ...] = ()

    def steps(self):
        return (*self.earlier, self)

    def isin_on(self, day):
        for step in reversed(self.steps()):
            if day >= step.effective:
                return step.new_isin
        return self.steps()[0].previous_isin

    def adjust_ledger(self, ledger):
        # Prefer verified face values for each dated transition.
        steps = {step.effective: step for step in self.steps()}
        actions = [event for event in ledger["actions"] if not (
            event["date"] in steps
            and any(kind in event.get("kind", "").lower() for kind in ("split", "sub-division", "subdivision"))
        )]
        actions.extend({"date": step.effective, "kind": "split", "multiplier": step.multiplier}
                       for step in steps.values())
        return {"actions": sorted(actions, key=lambda event: event["date"]),
                "sources": list(dict.fromkeys([*ledger["sources"],
                                              *(url for step in steps.values() for url in step.sources)]))}


SPLITS = {
    # NSE Clearing identifies the old ISIN and 5:1 split; the issuer's NSE
    # filing includes depository confirmations of the new ISIN/effective date.
    "NSE:KAPSTON": Split(
        "INE542Z01028", "INE542Z01036", "2026-12-10", 5,
        ("https://nsearchives.nseindia.com/content/circulars/CMPT77842.pdf",
         "https://nsearchives.nseindia.com/corporate/KAPSTON_08122026115209_KSLISINACTIVATION_FINAL.pdf"),
    ),
    # Official circulars + exact pre-split NSE session receipt (24 Jun).
    # The prior candles must still be retrieved/validated by the normal
    # archive path; a transition is not itself chart coverage.
    "NSE:BANSALWIRE": Split(
        "INE0B9K01025", "INE0B9K01033", "2026-10-16", 5,
        ("https://nsearchives.nseindia.com/content/circulars/CML76879.pdf",
         "https://nsearchives.nseindia.com/corporate/BANSALWIRE_27082025195159_Annual_Report_2025.pdf"),
    ),
    "NSE:GNRL": Split(
        "INE207H01018", "INE207H01026", "2026-11-05", 10,
        ("https://nsearchives.nseindia.com/content/circulars/CMPT77284.pdf",
         "https://www.msei.in/markets/equity/get-quotes/default?symbol=GNRL"),
    ),
    # Clearing confirms the old ISIN and ratio; the listing circular sets the new trading ISIN.
    "NSE:INTERARCH": Split(
        "INE00M901018", "INE00M901026", "2026-11-30", 5,
        ("https://nsearchives.nseindia.com/content/circulars/CMPT77615.pdf",
         "https://nsearchives.nseindia.com/content/circulars/CML77622.pdf"),
    ),
    "NSE:JSWDULUX": Split(
        "INE133A01011", "INE133A01029", "2026-10-22", 10,
        ("https://nsearchives.nseindia.com/content/circulars/CML77001.pdf",
         "https://www.msei.in/SX-Content/Circulars/2026/October/Circular-19832.pdf"),
    ),
    # BSE trading ex-date precedes the depository's accounting effective date.
    "BSE:REMAGNET": Split(
        "INE519N01014", "INE519N01022", "2026-09-25", 10,
        ("https://www.bseindia.com/downloads/UploadDocs/Notices/20260923-44/20260923-44.pdf",
         "https://www.cdslindia.com/eservices/Publications/DownloadFile?eventID=DP2026-662&method=communique"),
    ),
    "BSE:JOJO": Split(
        "INE312M01024", "INE312M01032", "2026-12-11", 5,
        ("https://www.bseindia.com/downloads/UploadDocs/Notices/20261208-6/20261208-6.pdf",
         "https://www.msei.in/SX-Content/Circulars/2026/December/Circular-20236.pdf"),
        earlier=(Split("INE312M01016", "INE312M01024", "2026-08-07", 2,
                       ("https://www.cdslindia.com/eservices/Publications/DownloadFile?eventID=DP2026-535&method=communique",
                        "https://noticeblue.com/circulars/2200c404-044d-4740-a8fb-fb60045eea09")),),
    ),
    "NSE:JLHL": Split(
        "INE682M01012", "INE682M01020", "2026-07-24", 5,
        ("https://nsearchives.nseindia.com/content/circulars/CML75329.pdf",
         "https://nsearchives.nseindia.com/corporate/JUPITER2023_25032026143446_Intimation_of_closure_of_trading_window_revised.pdf"),
    ),
    "NSE:KRISHANA": Split(
        "INE506W01012", "INE506W01020", "2026-07-03", 5,
        ("https://nsearchives.nseindia.com/content/circulars/CMPT74990.pdf",
         "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_174003_13072026123528_iXBRL_WEB.html"),
    ),
    "NSE:POCL": Split(
        "INE063E01053", "INE063E01061", "2026-07-21", 2.5,
        ("https://nsearchives.nseindia.com/content/circulars/CMPT75268.pdf",
         "https://nsearchives.nseindia.com/content/circulars/CML75265.pdf"),
    ),
    "NSE:TCC": Split(
        "INE887D01016", "INE887D01024", "2026-09-04", 5,
        ("https://nsearchives.nseindia.com/content/circulars/CMPT76138.pdf",
         "https://nsearchives.nseindia.com/content/circulars/CML76157.pdf"),
    ),
    "NSE:TDPOWERSYS": Split(
        "INE419M01027", "INE419M01035", "2026-08-24", 2,
        ("https://nsearchives.nseindia.com/content/circulars/CML74065.pdf",
         "https://nsearchives.nseindia.com/content/circulars/CML75855.pdf"),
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


# Issuer's 13 November financial filing confirms the BSE SME listing date;
# BSE listing notice 20260720-24 identifies the same scrip/ISIN. This is
# admission evidence, not a candle or permission to shorten the gate.
_VERIFIED_LISTING_STARTS = {
    "BSE:MILLWORKS": ("INE1SRC01010", "2026-07-21", (
        "https://millworksindia.com/wp-content/uploads/2026/11/Financial-Result_30.09.2026.pdf",
        "https://www.bseindia.com/downloads/UploadDocs/Notices/20260720-24/20260720-24.pdf",
    )),
}

# Partly paid offers and demergers need their own separately verified basis.
_FULLY_PAID_RIGHTS = {
    "NSE:CAMLINFINE": (
        "INE052I01032", "2026-12-18", 51, 290, 74,
        "https://nsearchives.nseindia.com/corporate/CAMLINFINE_15122026195938_SE_Disclosure_-_Letter_of_Offer_-_15122026_.pdf",
        "https://www.msei.in/markets/equity/get-quotes/default?symbol=CAMLINFINE",
    ),
}
_RIGHTS_METHOD = "https://nsearchives.nseindia.com/content/circulars/FAOP60154.pdf"


def adjust_rights(listing, isin, ledger, rows):
    terms = _FULLY_PAID_RIGHTS.get(listing)
    if not terms or isin != terms[0]:
        return ledger, None
    _, ex_date, rights, existing, issue_price, *sources = terms
    events = [event for event in ledger["actions"] if event["date"] == ex_date]
    if len(events) != 1 or "rights" not in events[0].get("kind", "").casefold() or events[0].get("multiplier") is not None:
        return ledger, None
    dates = [day for day, _ in rows]
    if ex_date not in dates[1:]:
        return ledger, None
    pos = dates.index(ex_date)
    cum_date, cum_bar = rows[pos - 1]
    _, ex_bar = rows[pos]
    for day, candle in ((cum_date, cum_bar), (ex_date, ex_bar)):
        if (candle.get("isin") != isin or candle.get("basis") != "venue-raw"
                or candle.get("url") not in market_archive.india_bar_sources("NSE", day)):
            return ledger, None
    cum_close = cum_bar.get("close")
    if type(cum_close) not in (int, float) or not isfinite(cum_close) or cum_close <= issue_price:
        return ledger, None
    # The NSE formula uses the last cum-rights close. Share volume stays in
    # the same units because the rights offer did not subdivide old shares.
    ex_price = (cum_close * existing + issue_price * rights) / (existing + rights)
    action = {**events[0], "multiplier": cum_close / ex_price, "volume_multiplier": 1.0}
    return {
        **ledger,
        "actions": [action if event is events[0] else event for event in ledger["actions"]],
        "sources": list(dict.fromkeys([*ledger["sources"], *sources, _RIGHTS_METHOD, cum_bar["url"], ex_bar["url"]])),
    }, {"session": ex_date, "reason": "verified_rights_terms", "action_kind": "rights",
        "isin": isin, "multiplier": action["multiplier"]}


def verified_listing_starts(identities):
    return {key: {"listing": key, "isin": isin, "listing_date": start,
                  "listing_sources": [{"url": url} for url in sources]}
            for key, (isin, start, sources) in _VERIFIED_LISTING_STARTS.items()
            if identities.get(key) == isin}


def split_transitions(identities, schedule):
    if not schedule:
        return {}
    start, end = next(iter(schedule)), next(reversed(schedule))
    return {listing: split for listing, split in SPLITS.items()
            if identities.get(listing) == split.new_isin and start < split.effective <= end}


def archive_identities_on(identities, schedule, day):
    """Use the same exact transition window as the chart reader, never an alias."""
    from .og_chart_advice import CHANNEL_HISTORY_SESSIONS

    window = dict(sorted(schedule.items())[-CHANNEL_HISTORY_SESSIONS:])
    if day not in window:
        return identities
    return {**identities, **{key: split.isin_on(day)
                             for key, split in split_transitions(identities, window).items()}}


async def read_bars(db, identities, schedule, observed, splits, *, include_feed=False):
    options = {"include_feed": True} if include_feed else {}
    current = await market_archive.read_bars(db, "india", identities, schedule, observed, **options)
    if not splits:
        return current
    prior_identities = defaultdict(dict)
    for key, split in splits.items():
        current[key] = {day: row for day, row in current.get(key, {}).items() if day >= split.effective}
        used = {split.isin_on(day) for day in schedule}
        for vintage, step in enumerate(reversed(split.steps())):
            if step.previous_isin in used:
                prior_identities[vintage][key] = step.previous_isin
    for exact in prior_identities.values():
        prior = await market_archive.read_bars(db, "india", exact, schedule, observed, **options)
        for key, history in prior.items():
            current[key].update({day: row for day, row in history.items() if splits[key].isin_on(day) == exact[key]})
    return current
