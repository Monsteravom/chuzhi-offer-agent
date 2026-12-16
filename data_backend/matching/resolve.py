"""Resolve a single raw school name from the command line.

Usage:
    python -m data_backend.matching.resolve "CMU"              # applied school
    python -m data_backend.matching.resolve "浙大" --entity undergraduate_school
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict

from common.db import connect
from data_backend.matching.resolver import APPLIED, load_resolver


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw_name")
    parser.add_argument(
        "--entity",
        choices=(APPLIED, "undergraduate_school"),
        default=APPLIED,
    )
    args = parser.parse_args()

    with connect() as conn:
        resolution = load_resolver(conn).resolve(args.raw_name, args.entity)
    print(json.dumps(asdict(resolution), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
