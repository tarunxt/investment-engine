"""Read-only market and issuer evidence for the editable Stage 2 query."""
import csv
import io
import json
import zipfile
import math
from contextlib import ExitStack
from datetime import datetime, timedelta

import ast
import asyncio

import httpx
from app.domains.scorecards.research import INDIA
from app.domains.scorecards.market_archive import bse_bar_csv_url
from app.domains.zerodha.upstox_history import daily_history
from app.domains.zerodha.upstox_quotes import load_instruments
from .issuer import issuer
from .discovery import at_close
from .query import compile_query, evaluate


def macd(closes, current):
    # Daily EMA(12) minus EMA(26) for the previous close and the current candle.
    if len(closes)<60 or not all(math.isfinite(p) and p>0 for p in [*closes,current]):
        return {}
    fast = slow = closes[0]
    for price in closes[1:]:
        fast += 2/13*(price-fast)
        slow += 2/27*(price-slow)
    return {"previous_macd":fast-slow, "macd":fast+2/13*(current-fast)-slow-2/27*(current-slow)}


async def daily_closes(client,cache,guard,instrument,stamp,last_session,calendar=()):
    key = f"bottom:query-closes:v1:{instrument}:{last_session}"
    cached = await cache.get(key)
    if cached:
        return json.loads(cached)
    first = (stamp.date() - timedelta(days=370)).isoformat()
    history = await daily_history(client, cache, guard, instrument, first, last_session,
                                  calendar=calendar if instrument.startswith("NSE_EQ|") else ())
    if history.reason or last_session not in history.candles or len(history.candles) < 60:
        return []
    closes = [history.candles[day].values[4] for day in sorted(history.candles)]
    await cache.set(key, json.dumps(closes), ex=86400)
    return closes


def archive_quotes(payload, venue, day, *, source=None):
    from .column_facts import number
    result = {}
    with ExitStack() as stack:
        if venue == "BSE" and source == bse_bar_csv_url(day):
            raw = io.BytesIO(payload)
        else:
            archive = stack.enter_context(zipfile.ZipFile(io.BytesIO(payload)))
            files = [f for f in archive.infolist() if f.filename.lower().endswith(".csv") and f.file_size <= 16_000_000]
            if len(files) != 1:
                raise ValueError("Unexpected exchange archive")
            raw = stack.enter_context(archive.open(files[0]))
        stream = stack.enter_context(io.TextIOWrapper(raw, encoding="utf-8-sig"))
        for row in csv.DictReader(stream):
            if row.get("TradDt") != day or venue == "NSE" and row.get("SctySrs") != "EQ":
                continue
            isin, price = row.get("ISIN"), number(row.get("ClsPric"))
            if not isin or price is None or price <= 0:
                continue
            key = venue + "_EQ|" + isin
            if key in result:
                result[key] = None  # Multiple series must not be paired by ISIN alone.
                continue
            values = {"price": price}
            reference = number(row.get("PrvsClsgPric"))
            if reference is not None and reference > 0:
                values["day_return"] = 100 * (price / reference - 1)
            volume = number(row.get("TtlTradgVol"))
            if volume is not None and volume >= 0:
                values["quote_volume"] = volume
            result[key] = values
    return {k: v for k, v in result.items() if v}


async def exchange_close(client, cache, venue, day):
    from . import market
    key = f"bottom:query:official-close:v1:{venue}:{day}"
    cached = await cache.get(key)
    if cached:
        return json.loads(cached)
    url = market.archive_url(venue, day)
    try:
        raw = await market.download(client, url) if venue == "BSE" else await market.archive_download(
            client, url.replace("nsearchives.", "archives."), url)
        result = await asyncio.to_thread(archive_quotes, raw, venue, day)
    except (httpx.HTTPError, ValueError, TimeoutError, zipfile.BadZipFile):
        await cache.set(key, "{}", ex=120)
        return {}
    if result:
        await cache.set(key, json.dumps(result), ex=3*86400)
    return result


async def closing_quote(client, cache, guard, instrument, day, previous_day):
    """Recover the actual closing session and preceding close from the same listing."""
    key = f"bottom:query:closing-quote:{instrument}:{previous_day}:{day}"
    stored = await cache.get(key)
    if stored:
        return json.loads(stored)
    history = await daily_history(client, cache, guard, instrument, previous_day, day,
                                  sessions=(previous_day, day))
    bars = history.candles
    if day not in bars:
        return {}
    close, volume = bars[day].values[4:6]
    values = {"price": close}
    if volume is not None:
        values["quote_volume"] = volume
    if previous_day in bars:
        values["day_return"] = 100 * (close / bars[previous_day].values[4] - 1)
        await cache.set(key, json.dumps(values), ex=3*86400)
    return values


async def apply_screen(client,cache,guard,settings,stamp,calendar,levels,series,state,coverage):
    """Filter new and carried setups in the confirmed technical universe. Never alter owned positions."""
    text = settings.get("screen_query","").strip()
    latest = settings.get("latest_results",False)
    spec = {"text":text,"latest_results":latest}
    if state.get("screen_query",{"text":"","latest_results":False})!=spec:
        state["setups"] = {}
    config = settings.get("discovery")
    if state.get("discovery") != config and config is not None:
        from .discovery import Discovery
        if state.get("discovery") is not None or config != Discovery().model_dump():
            state["setups"] = {}
    state["discovery"] = config
    state["screen_query"] = spec
    if not text or coverage is None:
        return levels
    root = compile_query(text)
    fields = {n.id[1:] for n in ast.walk(root) if isinstance(n,ast.Name)}
    need_macd = bool(fields & {"macd","previous_macd"})
    master = await load_instruments(client) if need_macd else {}
    previous = max((d for d in calendar if d<stamp.date().isoformat()),default=None)
    quarter_start = stamp.replace(month=(stamp.month-1)//3*3+1,day=1)
    quarter = (quarter_start-timedelta(days=1)).strftime("%b %Y")
    gate = asyncio.Semaphore(4)

    async def check(k):
        bars = series.get(k) or []
        setup = state["setups"].get(k) or levels[k]
        if not setup.get("discovery_flags") and not setup.get("member"):
            return k,"outside"
        if not bars or bars[-1]["end"]!=stamp.isoformat():
            return k,"missing"
        close = bars[-1]["close"]
        if k not in state["setups"] and not at_close(setup, close):
            return k,"outside"
        values = {"price":close,"day_return":100*(close/setup["previous"]-1)}
        async with gate:
            if latest or fields-{"price","day_return","macd","previous_macd"}:
                try:
                    published,_ = await issuer(client,cache,k,isin=setup.get("isin"))
                    values.update(published)
                except (httpx.HTTPError,ValueError,KeyError,IndexError):
                    pass
            result = evaluate(root,values)
            if result is None and need_macd and previous and k in master:
                try:
                    closes = await daily_closes(client,cache,guard,master[k],stamp,previous,calendar)
                    values.update(macd(closes,close))
                    result = evaluate(root,values)
                except (httpx.HTTPError,ValueError,KeyError,IndexError):
                    pass
            if latest and values.get("quarter")!=quarter and result is not False:
                result = False if values.get("quarter") else None
        return k, "passed" if result is True else "excluded" if result is False else "missing"

    checked = await asyncio.gather(*(check(k) for k in sorted(set(levels)|set(state["setups"]))))
    results = dict(checked)
    for k in list(state["setups"]):
        if results[k]!="passed":
            del state["setups"][k]
    coverage.update(query_passed=sum(r=="passed" for r in results.values()),
                    query_excluded=sum(r=="excluded" for r in results.values()),
                    query_missing=sum(r=="missing" for r in results.values()))
    return {k:v for k,v in levels.items() if results[k]=="passed"}
