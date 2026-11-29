#!/usr/bin/env python
"""Fetch the eBird species taxonomy and preview or apply the import."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from vibirding.db.session import build_session_factory  # noqa: E402
from vibirding.services.taxonomy import (  # noqa: E402
    EbirdTaxonomyAdapter,
    TaxonomyService,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="导入 eBird 物种名录")
    parser.add_argument("--dry-run", action="store_true", help="预演新增、更新和跳过的物种，不写入数据库")
    args = parser.parse_args()

    entries = EbirdTaxonomyAdapter().fetch_entries()
    taxonomy = TaxonomyService(build_session_factory())
    if args.dry_run:
        plan = taxonomy.plan_import(entries)
        print(f"eBird 名录预演：新增 {plan.added}，更新 {plan.updated}，跳过 {plan.skipped}。")
    else:
        records = taxonomy.import_entries(entries)
        print(f"eBird 物种名录导入完成：{len(records)} 条 species。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
