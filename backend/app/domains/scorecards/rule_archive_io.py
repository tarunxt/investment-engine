"""Bound wide rule-history database I/O; preserve successful work across timeouts."""
from time import monotonic

from . import market_archive

READ_LISTINGS = 50
WRITE_LISTINGS = 12
READ_BUDGET = 8
WRITE_BUDGET = 25


def groups(items, size):
    keys = list(items)
    for start in range(0, len(keys), size):
        yield {key: items[key] for key in keys[start:start + size]}


async def read(identities, schedule, known_at, stats):
    """Return completed partitions even if a later database read times out."""
    started = monotonic()
    result = {}
    attempted = 0
    for group in groups(identities, READ_LISTINGS):
        left = READ_BUDGET - (monotonic() - started)
        if left <= 0:
            break
        rows = await market_archive.read_cached(market_archive.read_bars, "us", group, schedule, known_at,
                                                timeout=min(4, left))
        result.update({key: rows[key] for key in group if key in rows})
        attempted += len(group)
    stats.update(archive_read_seconds=round(monotonic() - started, 3),
                 archive_read_listings_attempted=attempted, archive_read_listings_total=len(identities))
    return result


async def write(identities, histories, stats, *, budget=WRITE_BUDGET):
    """Commit small independent transactions so one deadline cannot roll back a whole warmup.

    Zero/partial inserts may be duplicates or unsupported rows, so treat them as
    unconfirmed (not missing). A subsequent warmup rechecks the public archive.
    """
    started = monotonic()
    total = 0
    unconfirmed = set(histories)
    for group in groups(histories, WRITE_LISTINGS):
        left = budget - (monotonic() - started)
        if left <= 0:
            break
        expected = sum(len(rows) for rows in group.values())
        written = await market_archive.write_cached(market_archive.store_bars, "us",
                       {key: identities[key] for key in group}, group, timeout=min(6, left))
        total += written
        if written == expected:
            unconfirmed.difference_update(group)
    stats.update(archive_write_seconds=round(monotonic() - started, 3),
                 archive_unconfirmed_listings=sorted(unconfirmed))
    return total
