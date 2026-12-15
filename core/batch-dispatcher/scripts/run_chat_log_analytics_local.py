import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "app"))

from chat_log_analytics_worker import handler  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Run chat-log-analytics worker locally.")
    parser.add_argument("--prompt-identifier", action="append", dest="prompt_identifiers", required=True)
    parser.add_argument("--start-date", dest="start_date")
    parser.add_argument("--end-date", dest="end_date")
    parser.add_argument("--category-hint-days", dest="category_hint_days", type=int)
    args = parser.parse_args()

    event = {
        "prompt_identifiers": args.prompt_identifiers,
    }
    if args.start_date:
        event["start_date"] = args.start_date
    if args.end_date:
        event["end_date"] = args.end_date
    if args.category_hint_days is not None:
        event["CATEGORY_HINT_DAYS"] = args.category_hint_days

    result = handler(event, None)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
