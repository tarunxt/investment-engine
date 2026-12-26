"""Validate, send and verify an immutable Cred-X edition (no brokerage credentials)."""
import argparse
import os
import secrets
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.domains.dashboard.market_review_schema import COLUMNS, DASHBOARD, INDICES, SECTORS, IST, Edition

from app.domains.dashboard.market_review_v2 import CombinedEdition, Reports, US_GROUPS, grant_digest, receipt_key, slot_for

BASE = "https://api.cred-x.in/dashboard/market-reviews"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def private_request(url, key_file, raw=None):
    if key_file is None:
        raise ValueError("Provide the private --key-file for this slot")
    key = key_file.read_text().strip()
    return Request(url, raw, {"Authorization": "Bearer " + key, "Content-Type": "application/json"})


def worker_grant(day, slot, key_file):
    if not key_file.exists():
        # Atomic create, restrictive permissions, retained locally for an identical retry.
        with os.fdopen(os.open(key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            f.write(secrets.token_hex(32))
    key = key_file.read_text().strip()
    if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("Invalid worker key file")
    return {"receipt_file": f"receipts/{day}.{slot}.worker.sha256", "sha256": grant_digest(day, slot, key)}


def send(raw, day, digest, slot, key_file=None):
    combined = slot in ("morning", "evening")
    request = private_request(f"{BASE}/publish/{day}/{slot}", key_file, raw) if combined else Request(
        BASE + "/publish", raw, {"Content-Type": "application/json"}, method="POST")
    for attempt in range(7):
        try:
            with build_opener(NoRedirect()).open(request, timeout=25) as response:
                posted = json.load(response)
            with urlopen(f"{BASE}/receipts/{day}?slot={slot}", timeout=15) as response:
                observed = json.load(response)
            if any(r["sha256"] != digest or r["date"] != day for r in (posted, observed)):
                raise ValueError("The stored receipt differs from the submitted edition")
            if combined and any(r.get("slot") != slot for r in (posted, observed)):
                raise ValueError("Receipt returned the wrong edition slot")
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
    parser.add_argument("action", choices=["contract", "check", "publish", "grant", "context", "preflight"])
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument("--version", type=int, choices=[1, 2], default=1)
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--slot", choices=["morning", "evening"])
    parser.add_argument("--key-file", type=Path)
    args = parser.parse_args()
    if args.action in ("grant", "context"):
        if not (args.date and args.slot and args.key_file):
            parser.error("Provide --date, --slot and --key-file")
        if args.action == "grant":
            print(json.dumps(worker_grant(args.date, args.slot, args.key_file)))
        else:
            request = private_request(f"{BASE}/context/{args.date}/{args.slot}", args.key_file)
            with build_opener(NoRedirect()).open(request, timeout=30) as response:
                print(json.dumps(json.load(response)))
        return
    if args.action == "contract":
        print(json.dumps({"schema": (CombinedEdition if args.version == 2 else Edition).model_json_schema(), **({"us_sections": US_GROUPS} if args.version == 2 else {}), "columns": COLUMNS, "sectors": SECTORS,
                          "indices": sorted(INDICES), "dashboard": sorted(DASHBOARD)}, indent=2))
        return
    if not args.file:
        parser.error("Provide the saved JSON edition")
    raw = args.file.read_bytes()
    if len(raw) > 384 * 1024:
        parser.error("Edition exceeds 384 KiB")
    report = Reports.validate_json(raw)
    if isinstance(report, Edition) and len(raw) > 192 * 1024:
        parser.error("Legacy edition exceeds 192 KiB")
    if report.cutoff > datetime.now(timezone.utc):
        parser.error("Cutoff is in the future")
    day, digest = report.date.isoformat(), hashlib.sha256(raw).hexdigest()
    slot = slot_for(report)
    result = {"date": day, "sha256": digest, "slot": slot, "receipt_file": f"receipts/{receipt_key(day,slot)}.sha256"}
    if args.action == "preflight":
        if not isinstance(report, CombinedEdition):
            parser.error("Preflight requires a combined edition")
        request = private_request(f"{BASE}/preflight/{day}/{slot}", args.key_file, raw)
        with build_opener(NoRedirect()).open(request, timeout=30) as response:
            observed = json.load(response)
        if observed != {"date": day, "slot": slot, "sha256": digest, "status": "validated"}:
            raise ValueError("Preflight did not validate these exact bytes")
        result["status"] = "validated"
    if args.action == "publish":
        result = send(raw, day, digest, slot, args.key_file)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
