"""Consolidated company observations shared by the screen and the scorecard."""
import asyncio
import json
import math
import re
from datetime import datetime
from urllib.parse import quote, urljoin, urlsplit

import httpx
from lxml import html
from .score_financials import score_financials
from . import screen_ratios
from .column_facts import statement_columns
from app.domains.scorecards.research import INDIA, download
from app.domains.zerodha.upstox_quote_guard import retry_after_seconds

COOLDOWN = "bottom:screener-in:cooldown:v1"
REQUEST_SLOT = "bottom:screener-in:request-slot:v1"
CONSOLIDATED_PATH = re.compile(r"/company/[A-Za-z0-9%&._-]+/consolidated/?")


class IssuerRateLimited(httpx.HTTPError):
    pass


class IssuerRedirect(ValueError):
    pass


async def download_issuer(client, cache, url):
    for hop in range(3):
        # Use one request cadence across screeners, scorecards and display workers.
        while True:
            if await cache.exists(COOLDOWN):
                raise IssuerRateLimited("Screener.in provider rate limit. Issuer requests are on cooldown.")
            if await cache.set(REQUEST_SLOT, "1", nx=True, ex=1):
                break
            await asyncio.sleep(0.25)
        try:
            return await download(client, url, follow_redirects=False), url
        except httpx.HTTPStatusError as exc:
            response = exc.response
            if response.status_code == 429:
                seconds = retry_after_seconds(response.headers.get("Retry-After") or "300")
                if not await cache.set(COOLDOWN, "1", nx=True, ex=seconds):
                    await cache.expire(COOLDOWN, seconds, gt=True)
                raise IssuerRateLimited("Screener.in provider rate limit. Issuer requests are on cooldown.") from exc
            location = response.headers.get("Location")
            if response.status_code not in (301, 302, 303, 307, 308) or not location:
                raise
            target = urlsplit(urljoin(url, location))
            if (hop == 2 or target.scheme != "https" or target.netloc != "www.screener.in"
                    or target.query or target.fragment or not CONSOLIDATED_PATH.fullmatch(target.path)):
                raise IssuerRedirect("Screener.in redirected away from a consolidated company page.") from exc
            url = target.geturl()


def verify_issuer(root, symbol):
    # Preserve identity on redirects and never mix consolidated and standalone columns.
    if not any(('/'+symbol+'/') in href or href.rstrip('/').endswith('/'+symbol)
               or href.split('symbol=')[-1].split('&')[0]==symbol for href in root.xpath('//a/@href')):
        raise ValueError("Issuer identity unavailable")


def financials(data, symbol):
    root = html.fromstring(data)
    verify_issuer(root,symbol)
    return score_financials(root)


def issuer_fields(root):
    """Read published consolidated figures independently of scorecard eligibility."""
    values = {}
    def number(text):
        try:
            n = float(text.strip().replace(",","").replace("%",""))
            return n if math.isfinite(n) else None
        except ValueError:
            return None

    for item in root.xpath('//ul[@id="top-ratios"]/li'):
        names = item.xpath('./span[@class="name"]')
        numbers = [number(n.text_content()) for n in item.xpath('.//span[@class="number"]')]
        if names and numbers:
            label = names[0].text_content().strip()
            if label=="Market Cap":
                values["cap"] = numbers[0]
            elif label=="ROCE":
                values["roce"] = numbers[0]
            elif label=="High / Low" and len(numbers)==2:
                values["high_52w"], values["low_52w"] = numbers

    def series(section,label):
        dates = root.xpath('//section[@id=$id]//table//thead/tr[last()]/th', id=section)[1:]
        for row in root.xpath('//section[@id=$id]//table//tbody/tr',id=section):
            cells = row.xpath('./td')
            if cells and " ".join(cells[0].text_content().replace("+","").split())==label:
                return {d.text_content().strip():number(c.text_content()) for d,c in zip(dates,cells[1:])}
        return {}

    def dates(values):
        result = {}
        for period, value in values.items():
            if value is None:
                continue
            try:
                result[datetime.strptime(period,"%b %Y")] = period
            except ValueError:
                pass
        return result

    quarters = dates(series("quarters","Sales") or series("quarters","Revenue"))
    if quarters:
        values["quarter"] = quarters[max(quarters)]
    debt = series("balance-sheet","Borrowings")
    balances = dates(debt)
    if balances:
        period = balances[max(balances)]
        capital = series("balance-sheet","Equity Capital").get(period)
        reserves = series("balance-sheet","Reserves").get(period)
        if debt[period] is not None and capital is not None and reserves is not None and capital+reserves>0:
            values["leverage"] = debt[period]/(capital+reserves)
    cash = series("cash-flow","Cash from Operating Activity")
    annual = dates(cash)
    if annual:
        values["operating_cash"] = cash[annual[max(annual)]]
    for subject, field in [("Compounded Sales Growth","sales_3y"),("Compounded Profit Growth","profit_3y")]:
        cells = root.xpath('//table[contains(@class,"ranges-table")][.//th[normalize-space()=$subject]]//tr[td[1][normalize-space()="3 Years:"]]/td[2]',subject=subject)
        if cells:
            values[field] = number(cells[0].text_content())
    return values


def issuer_url(listing):
    symbol = listing.split(":", 1)[1]
    return "https://www.screener.in/company/" + quote(symbol, safe="") + "/consolidated/"


async def issuer(client, cache, listing):
    symbol = listing.split(":",1)[1]
    key = "bottom:query-issuer:v5:"+listing
    raw = await cache.get(key)
    if raw:
        return json.loads(raw)
    page, url = await download_issuer(client, cache, issuer_url(listing))
    root = html.fromstring(page)
    verify_issuer(root,symbol)
    fields = issuer_fields(root)
    fields['display'] = statement_columns(root)
    fields['screen_source'] = screen_ratios.source(root)
    observed = datetime.now(INDIA)
    try:
        score_facts = score_financials(root)
        if (observed.replace(tzinfo=None)-datetime.strptime(score_facts["quarter"],"%b %Y")).days>200:
            score_facts = {k: score_facts[k] for k in ("basis", "quarter")}
            score_facts["error"] = "Latest reported quarter exceeds the 200-day freshness limit"
    except ValueError as exc:
        score_facts = {"error": str(exc)}
    score_facts.update(source=url, observed=observed.isoformat())
    if "error" not in score_facts:
        await cache.set("bottom:verified-financials:v2:"+listing, json.dumps(score_facts,allow_nan=False), ex=86400)
    result = [fields,score_facts]
    await cache.set(key,json.dumps(result,allow_nan=False),ex=300)
    return result


async def facts(client, cache, listing, *, cached_only=False):
    saved = await cache.get("bottom:verified-financials:v2:"+listing)
    if saved:
        return json.loads(saved)
    if cached_only:
        return dict(source=issuer_url(listing), error="No cached issuer financials for the closing edition.")
    for attempt in range(2):
        try:
            _, score_facts = await issuer(client, cache, listing)
            return score_facts
        except httpx.TransportError as exc:
            reason = type(exc).__name__
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            reason = f"Source returned HTTP {status}"
            if status not in (502, 503, 504):
                break
        except IssuerRateLimited as exc:
            reason = str(exc)
            break
        except (ValueError, KeyError, IndexError) as exc:
            reason = str(exc) or type(exc).__name__
            break
        if attempt == 0:
            await asyncio.sleep(0.2)
    return dict(source=issuer_url(listing), observed=datetime.now(INDIA).isoformat(), error=reason)
