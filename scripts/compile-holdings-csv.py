#!/usr/bin/env python3
"""Build a private Cred-X holdings or workflow parameters edition."""

import argparse
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.domains.scorecards.csv_scorecard_schema import INPUTS, headers_for

EXCHANGES = {"india": {"NSE", "BSE"}, "us": {"NASDAQ", "NYSE", "NYSEAMERICAN", "NYSEARCA"}}
METRICS = tuple(key for key, _, _ in INPUTS)


def compile_rows(capture):
    market = capture["market"]
    if market not in EXCHANGES:
        raise ValueError("Choose india or us.")
    stamp = datetime.fromisoformat(capture["captured"])
    if stamp.utcoffset() is None:
        raise ValueError("Include the capture timestamp's timezone offset.")
    keys = set()
    rows = []
    blanks = 0
    for holding in capture["holdings"]:
        name = holding["name"].strip()
        symbol, exchange = holding["symbol"].upper().strip(), holding["exchange"].upper().strip()
        key = exchange, symbol
        if not name or exchange not in EXCHANGES[market] or not re.fullmatch(r"[A-Z0-9&_.-]{1,64}", symbol) or key in keys:
            raise ValueError("Each holding must have a company name and a distinct verified listing in this market.")
        keys.add(key)
        values = holding["values"]
        if set(values) != set(METRICS):
            raise ValueError("Supply all 33 metric keys, using null when the source has no usable value.")
        if any(value is not None and (type(value) not in {float, int} or not math.isfinite(value))
               for value in values.values()):
            raise ValueError("Metric values must be finite numbers or null.")
        identity = [symbol, exchange] if market == "us" else [symbol, ""] if exchange == "NSE" else ["", symbol]
        rows.append([name, *identity, stamp.isoformat(timespec="seconds"), *(values[key] for key in METRICS)])
        blanks += sum(value is None for value in values.values())
    if not rows:
        raise ValueError("There are no active holdings to compile.")
    return market, stamp, rows, blanks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path.cwd())
    parser.add_argument("--run-number", type=int, help="Name the CSV for the frozen Stage 2 run.")
    args = parser.parse_args()
    if args.run_number is not None and args.run_number < 1:
        parser.error("The run number must be positive.")
    market, stamp, rows, blanks = compile_rows(json.loads(args.capture.read_text(encoding="utf-8")))
    prefix = "current-portfolio" if args.run_number is None else f"run-{args.run_number}-parameters"
    path = args.output_dir / f"{prefix}-{market}-33-input-{stamp:%Y-%m-%d-%H%M%S}.csv"
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(headers_for(market))
        writer.writerows(rows)
    print(f"{path} · {len(rows)} {'holdings' if args.run_number is None else 'listings'} · {blanks} unavailable values")


if __name__ == "__main__":
    main()
