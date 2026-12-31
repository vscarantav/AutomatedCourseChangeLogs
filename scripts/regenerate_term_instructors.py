"""Standalone entry point for regenerating the Term Instructors View HTML report.

Used by `.github/workflows/regenerate-term-instructors.yml` (triggered from the
Institutional View's floating "Regenerate Summaries" button via Apps Script) and
also runnable directly from the command line.
"""

import argparse
import json
import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from term_report import regenerate_term_instructors_report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Regenerate the Instructors View Term report and Gemini summaries from selected items."
    )
    parser.add_argument(
        "--report-key",
        required=True,
        help="Report key matching data/term_reports/<report_key>.json (e.g. term_report_2027_Term1).",
    )
    parser.add_argument(
        "--selections-file",
        default="",
        help="Optional path to a JSON file containing selected_ids.",
    )
    parser.add_argument(
        "--selections-json",
        default="",
        help="Optional JSON array string of selected item IDs (e.g. '[\"abc123\"]').",
    )
    parser.add_argument(
        "--no-ai",
        action="store_true",
        help="Skip Gemini API calls and build fallback summaries locally.",
    )
    args = parser.parse_args(argv)

    selected_ids = None
    raw_json = str(args.selections_json or "").strip()
    if raw_json:
        parsed = json.loads(raw_json)
        if isinstance(parsed, list):
            selected_ids = [str(x).strip() for x in parsed if str(x).strip()]
        elif isinstance(parsed, dict):
            vals = parsed.get("selected_ids") or parsed.get("selected_item_ids") or []
            selected_ids = [str(x).strip() for x in vals if str(x).strip()]
        else:
            raise ValueError("--selections-json must be a JSON list or object.")

    out_path = regenerate_term_instructors_report(
        ROOT_DIR,
        args.report_key,
        selected_ids=selected_ids,
        selections_file=(args.selections_file or None),
        use_ai=not args.no_ai,
        auto_publish=False,
    )
    print(f"Successfully regenerated Instructors View: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
