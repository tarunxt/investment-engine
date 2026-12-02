"""Read a JSON benchmark from disk and write its evaluation report to standard output."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.domains.scorecards.rebalance_evaluation import evaluate
from app.domains.scorecards.universe import digest


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate JSON object key")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--digest", action="store_true", help="print the canonical digest of a frozen evidence object")
    args = parser.parse_args(argv)
    try:
        if args.input.stat().st_size > 20_000_000:
            raise ValueError("Offline input exceeds byte bound")
        data = json.loads(args.input.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        report = digest(data) if args.digest else evaluate(data)
        output = json.dumps(report, allow_nan=False, indent=2, sort_keys=True)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        parser.exit(2, f"Rebalance replay rejected its input ({type(exc).__name__}).\n")
    print(output)


if __name__ == "__main__":
    main()
