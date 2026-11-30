#!/usr/bin/env python
"""Preview or apply the D3 identity backfill using the local catalog."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vibirding.db.session import build_engine, build_session_factory  # noqa: E402
from vibirding.services.life_list import LifeListService  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="按确认批次及本地名录回填观测身份")
    parser.add_argument("--apply", action="store_true", help="写入身份状态和版本，默认只读预演")
    args = parser.parse_args()

    engine = build_engine()
    try:
        counts = LifeListService(build_session_factory(engine)).backfill_identities(apply=args.apply)
    finally:
        engine.dispose()

    print(f"{'实际转正' if args.apply else '预演候选'} {sum(counts.values())} 条观测。")
    for (label, species_id), count in sorted(counts.items()):
        print(f"{label}\t{species_id}\t{count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
