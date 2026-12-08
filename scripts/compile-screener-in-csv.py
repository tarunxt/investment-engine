#!/usr/bin/env python3
"""Build an India Output 2 CSV from browser captures of the same Screener.in query."""

import argparse
import csv
from datetime import datetime
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.domains.scorecards.csv_scorecard_schema import CSV_HEADERS, EDITION_PREFIX, INPUTS

IST = ZoneInfo("Asia/Kolkata")
REQUIRED = {key for key, _, _ in INPUTS}


def compile_views(views):
    if not views or not views[0]["query"].strip():
        raise ValueError("Capture the saved Screener.in query and its results.")
    views = sorted(views, key=lambda view: view["captured"])
    editions = [datetime.fromisoformat(view["captured"]).astimezone(IST) for view in views]
    if editions[-1].date() != editions[0].date():
        raise ValueError("Capture each view on the same IST date.")
    listings = {}
    expected = None
    for view in views:
        head = view["head"]
        if view["query"] != views[0]["query"] or head[:2] != ["screen row", "name"] or len(set(head)) != len(head):
            raise ValueError("Use the same saved query and unique column headers in every view.")
        count = re.match(r"^(\d+) results? found", view["result"] or "")
        zero = view["result"] in ("0 results found", "No results found", "No companies found")
        if (not count and not zero) or (int(count[1]) if count else 0) != len(view["rows"]):
            raise ValueError("Capture every result page or record the verified zero result.")
        current = set()
        for number, name, url, *cells in view["rows"]:
            parsed = urlsplit(url)
            path = re.fullmatch(r"/company/([A-Z0-9&._-]+)(?:/consolidated)?/?", parsed.path)
            if parsed.scheme != "https" or parsed.netloc != "www.screener.in" or not path or len(cells) != len(head) - 2:
                raise ValueError(f"Invalid company row in the capture for {name}.")
            code = path[1]
            if code in current:
                raise ValueError(f"Duplicate company code {code}.")
            current.add(code)
            values = listings.get(code, (number, name, {}))[2]
            for key, value in zip(head[2:], cells, strict=True):
                if key not in REQUIRED:
                    continue
                if key in values and values[key] != value:
                    raise ValueError(f"{code} changed between captures ({key}). Capture the views again.")
                values[key] = value
            listings[code] = (number, name, values)
        if expected is not None and current != expected:
            raise ValueError("The result set changed between captures. Capture the views again.")
        expected = current
    timestamp = editions[-1].isoformat(timespec="seconds")
    result = []
    for code, (_, name, values) in sorted(listings.items(), key=lambda item: item[1][0]):
        if missing := REQUIRED - values.keys():
            raise ValueError(f"{code} is missing columns: {', '.join(sorted(missing))}.")
        result.append([name, "" if code.isdigit() else code, code if code.isdigit() else "", timestamp,
                       *(values[key] for key, _, _ in INPUTS)])
    return editions[-1], result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="JSON array of browser capture views")
    parser.add_argument("--output-dir", type=Path, default=Path.cwd())
    args = parser.parse_args()
    timestamp, rows = compile_views(json.loads(args.capture.read_text(encoding="utf-8")))
    path = args.output_dir / f"{EDITION_PREFIX}{timestamp:%Y-%m-%d-%H%M%S}.csv"
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(CSV_HEADERS)
        writer.writerows(rows)
    print(path)


if __name__ == "__main__":
    main()
