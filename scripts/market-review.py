"""Validate, send and verify an immutable Cred-X edition (no brokerage credentials)."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.domains.dashboard.market_review_schema import COLUMNS, DASHBOARD, INDICES, SECTORS, IST, Edition

BASE = "https://api.cred-x.in/dashboard/market-reviews"


def send(raw, day, digest, slot):
    request = Request(BASE + "/publish", raw, {"Content-Type": "application/json"}, method="POST")
    for attempt in range(7):
        try:
            with urlopen(request, timeout=25) as response:
                posted = json.load(response)
            with urlopen(f"{BASE}/receipts/{day}?slot={slot}", timeout=15) as response:
                observed = json.load(response)
            if any(r["sha256"] != digest or r["date"] != day for r in (posted, observed)):
                raise ValueError("The stored receipt differs from the submitted edition")
            return observed
        except HTTPError as error:
            if error.code not in {403, 429, 502, 503, 504} or attempt == 6:
                raise
        except (URLError, TimeoutError):
            if attempt == 6:
                raise
        sleep(min(60, 5 * 2**attempt))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["contract", "check", "publish"])
    parser.add_argument("file", nargs="?", type=Path)
    args = parser.parse_args()
    if args.action == "contract":
        print(json.dumps({"schema": Edition.model_json_schema(), "columns": COLUMNS, "sectors": SECTORS,
                          "indices": sorted(INDICES), "dashboard": sorted(DASHBOARD)}, indent=2))
        return
    if not args.file:
        parser.error("Provide the saved JSON edition")
    raw = args.file.read_bytes()
    if len(raw) > 192 * 1024:
        parser.error("Edition exceeds 192 KiB")
    report = Edition.model_validate_json(raw)
    if report.cutoff > datetime.now(timezone.utc):
        parser.error("Cutoff is in the future")
    day, digest = report.date.isoformat(), hashlib.sha256(raw).hexdigest()
    slot = "early" if report.cutoff.astimezone(IST).hour < 6 else "daily"
    suffix = ".early" if slot == "early" else ""
    result = {"date": day, "sha256": digest, "slot": slot, "receipt_file": f"receipts/{day}{suffix}.sha256"}
    if args.action == "publish":
        result = send(raw, day, digest, slot)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
