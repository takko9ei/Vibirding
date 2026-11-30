#!/usr/bin/env python
"""Check D3 identity backfill and review in a new disposable loopback database."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text

from check_v3_d3_life_list import MOMENT, RESULTS, ROOT, check, confirm, draft, get, serve
from check_v3_b4_backup import database_state, fixture_database
from vibirding.api.app import create_app
from vibirding.db.models import ObservationRow, SpeciesRow
from vibirding.db.session import build_engine, build_session_factory
from vibirding.services.taxonomy import EbirdTaxonomyAdapter
from vibirding.tools.bird_id import BirdIdTool

BACKFILL, MANUAL, SECOND, STALE = (uuid4() for _ in range(4))
REVIEW_PATH = "/api/life-list/review/confirm"
NAMES = {BACKFILL: "灰喜鹊", MANUAL: "普通鸬鹚", SECOND: "家燕"}


def run_backfill(url, *args):
    result = subprocess.run(
        [sys.executable, "scripts/backfill_observation_identity.py", *args],
        cwd=ROOT, env={**os.environ, "DATABASE_URL": url}, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    print(result.stdout, end="", flush=True)
    return result.stdout.splitlines()


def seed_manual_pair(factory):
    with factory.begin() as session:
        for label, day in (("鸬鹚原始别名", "2019-05-01"), ("鸬鹚缺日期原标签", None)):
            session.add(ObservationRow(
                id=uuid4(), timestamp=MOMENT, species_id=MANUAL, species=label, obs_date=day,
                raw_note=f"合成待复核 · {label}", source="fixture", identity_status="pending_review",
            ))


def seed(client, factory):
    with factory.begin() as session:
        session.add_all([
            SpeciesRow(id=species_id, canonical_chinese_name=label, taxonomy_source="fixture", taxonomy_key=str(species_id))
            for species_id, label in NAMES.items()
        ])
    ids = confirm(
        client, draft("older", BACKFILL, "旧灰喜鹊别名", "2018-05-01"),
        draft("later", BACKFILL, "另一个灰喜鹊别名", "2022-05-01"),
        draft("second", SECOND, "旧家燕标签", "2022-05-01"),
        draft("stale", STALE, "名录失效的标签", "2022-05-01"),
        draft("unmapped", None, "无法映射的标签", "2022-05-01"),
        draft("linked_unmapped", BACKFILL, "已排除的标签", "2022-05-01"),
        draft("confirmed", BACKFILL, "已确认标签", "2022-05-01"),
    )
    with factory.begin() as session:
        # Reproduce the legacy 0005 classifications on observations from a real batch write.
        for key in ("older", "later", "second"):
            session.get(ObservationRow, UUID(ids[key])).identity_status = "pending_review"
        session.get(ObservationRow, UUID(ids["linked_unmapped"])).identity_status = "unmapped"
        standalone = ObservationRow(
            id=uuid4(), timestamp=MOMENT, species_id=BACKFILL, species="单条灰喜鹊",
            raw_note="合成旧单条观测", source="fixture", identity_status="pending_review",
        )
        ids["standalone"] = str(standalone.id)
        session.add(standalone)
    seed_manual_pair(factory)
    return ids


def rows_by_id(factory):
    with factory() as session:
        return {row["id"]: row for row in session.scalars(text("SELECT to_jsonb(o) FROM observations AS o"))}


def review_group(overview, species_id):
    return next(group for group in overview["pending_review_groups"] if group["species_id"] == str(species_id))


def acceptance_backfill(client, factory, url, params, ids):
    before = database_state(params)
    rows = rows_by_id(factory)
    summary = [f"{NAMES[SECOND]}\t{SECOND}\t1", f"{NAMES[BACKFILL]}\t{BACKFILL}\t2"]
    check("回填", "默认 dry-run 输出总数和按物种汇总", run_backfill(url) == ["预演候选 3 条观测。", *summary])
    check("回填", "dry-run 前后所有表数据相同", database_state(params) == before)
    check("回填", "--apply 输出实际转正总数和物种汇总", run_backfill(url, "--apply") == ["实际转正 3 条观测。", *summary])
    after = rows_by_id(factory)
    expected = dict(rows)
    for key in ("older", "later", "second"):
        row = rows[ids[key]]
        assert row["session_id"] and row["species_id"]
        expected[ids[key]] = {**row, "identity_status": "confirmed", "version": row["version"] + 1}
    check("回填", "有确认批次且可解析的三条只更新状态和版本", all(
        after[ids[key]] == expected[ids[key]] for key in ("older", "later", "second")
    ))
    stale = after[ids["stale"]]
    check("回填", "有确认批次但 ID 不可解析的记录仍待复核", stale == rows[ids["stale"]]
          and stale["session_id"] and stale["species_id"] is None
          and stale["unresolved_species_id"] == str(STALE) and stale["identity_status"] == "pending_review")
    standalone = after[ids["standalone"]]
    check("回填", "无确认批次但 ID 可解析的记录仍待复核", standalone == rows[ids["standalone"]]
          and standalone["session_id"] is None and standalone["species_id"] == str(BACKFILL)
          and standalone["identity_status"] == "pending_review")
    other_tables = database_state(params)
    check("回填", "unmapped 与已确认状态不参与回填，其他表数据相同", after == expected and all(
        other_tables[table] == before[table] for table in before if table != "observations"
    ))
    check("回填", "重复 --apply 和后续预演均为 0 条且无写入",
          run_backfill(url, "--apply") == ["实际转正 0 条观测。"]
          and run_backfill(url) == ["预演候选 0 条观测。"] and rows_by_id(factory) == after)
    overview = get(client, "/api/life-list")
    species = get(client, f"/api/life-list/{BACKFILL}")["species"]
    check("回填", "清单计入回填观测，首见使用旧观测日期和原标签", overview["species_count"] == 2
          and species["observation_count"] == 3 and species["first_seen"]["observation_id"] == ids["older"]
          and species["first_seen"]["species_label"] == "旧灰喜鹊别名")


def acceptance_review(client, factory, ids):
    overview = get(client, "/api/life-list")
    group = review_group(overview, MANUAL)
    unresolved = next(item for item in overview["pending_review_groups"] if item["species_id"] is None)
    check("复核", "按名录展示名合并别名并提供条数和版本，未解析组保留原展示名",
          group["species_label"] == NAMES[MANUAL] and group["observation_count"] == 2
          and [target["version"] for target in group["observations"]] == [1, 1]
          and unresolved["species_label"] == "名录失效的标签" and unresolved["observation_count"] == 1
          and unresolved["observations"][0]["observation_id"] == ids["stale"])

    targets = group["observations"]
    request = {"species_id": str(MANUAL), "observations": targets}
    check("复核", "拒绝重复 ID、空批次、空物种和无效版本", all(
        client.post(REVIEW_PATH, json={**request, **change}).status_code == 422
        for change in ({"observations": targets * 2}, {"observations": []}, {"species_id": None},
                       {"observations": [{**targets[0], "version": True}]})
    ))
    edited = targets[-1]["observation_id"]
    response = client.patch(f"/api/observations/{edited}", json={"version": 1, "place": "并行编辑地点"})
    assert response.status_code == 200 and response.json()["version"] == 2, response.text
    before = rows_by_id(factory)
    check("复核", "有一条版本过期时整组返回 409 且不写入",
          client.post(REVIEW_PATH, json=request).status_code == 409 and rows_by_id(factory) == before)
    check("复核", "名录不存在或目标关联不符时整组返回 409 且不写入",
          client.post(REVIEW_PATH, json={**request, "species_id": str(STALE)}).status_code == 409
          and client.post(REVIEW_PATH, json={**request, "species_id": str(SECOND)}).status_code == 409
          and rows_by_id(factory) == before)

    group = review_group(get(client, "/api/life-list"), MANUAL)
    request = {"species_id": str(MANUAL), "observations": group["observations"]}
    response = client.post(REVIEW_PATH, json=request)
    after = rows_by_id(factory)
    expected = dict(before)
    for target in group["observations"]:
        observation_id = target["observation_id"]
        expected[observation_id] = {**before[observation_id], "identity_status": "confirmed", "version": target["version"] + 1}
    check("复核", "整组确认只改目标状态和版本，保留原标签、日期和其他字段",
          response.status_code == 200 and response.json() == {"confirmed_count": 2} and after == expected)
    overview = get(client, "/api/life-list")
    drill = get(client, f"/api/life-list/{MANUAL}")
    check("复核", "整组确认使种数从 2 增至 3，新增 2 条观测，日期统计沿用 D3",
          overview["species_count"] == 3 and drill["species"]["observation_count"] == 2
          and drill["species"]["first_seen"]["observation_id"] == edited
          and drill["species"]["last_seen"] == drill["species"]["first_seen"]
          and not any(item["species_id"] == str(MANUAL) for item in overview["pending_review_groups"]))
    replay = client.post(REVIEW_PATH, json=request)
    check("复核", "重复提交同一批次返回 0 且无额外版本递增",
          replay.status_code == 200 and replay.json() == {"confirmed_count": 0} and rows_by_id(factory) == after)

    target = review_group(overview, BACKFILL)["observations"]
    response = client.post(REVIEW_PATH, json={"species_id": str(BACKFILL), "observations": target})
    check("复核", "同一接口确认单条，已计种的观测数从 3 增至 4",
          response.status_code == 200 and response.json() == {"confirmed_count": 1}
          and get(client, f"/api/life-list/{BACKFILL}")["species"]["observation_count"] == 4)


def acceptance_browser(browser, base, width, observation_count):
    with browser.new_context(viewport={"width": width, "height": 700}, has_touch=width == 360) as context:
        context.route("**/*", lambda route: (
            route.continue_() if route.request.url.startswith(f"{base}/") else route.abort()
        ))
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(f"{base}/life-list")
        pending = page.get_by_role("region", name="身份待复核 · 3 条")
        expect(pending.get_by_role("heading", name="普通鸬鹚 · 2 条")).to_be_visible()
        expect(pending.get_by_role("button", name="确认整组")).to_have_count(1)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        action = pending.get_by_role("button", name="确认整组 普通鸬鹚")
        if width == 360:
            action.tap()
        else:
            action.press("Enter")
        expect(page.get_by_role("status").get_by_text("已确认 2 条观测。", exact=True)).to_be_visible()
        remaining = page.get_by_role("region", name="身份待复核 · 1 条")
        expect(remaining.get_by_role("heading", name="名录失效的标签 · 1 条")).to_be_visible()
        expect(remaining.get_by_role("button")).to_have_count(0)
        page.get_by_role("link", name="普通鸬鹚", exact=True).click()
        expect(page.get_by_role("heading", name=f"全部观测 · {observation_count} 条")).to_be_visible()
        check("浏览器复核", f"{width}px 分组计数、整组确认、未解析组、刷新后钻取及无横向溢出",
              not errors and page.evaluate("document.documentElement.scrollWidth <= innerWidth"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True, help="Port of a disposable loopback PostgreSQL instance")
    parser.add_argument("--pg-user", default="vibirding")
    parser.add_argument("--chromium", help="Path to a local Chromium binary")
    args = parser.parse_args()
    with ExitStack() as cleanup:
        url, params = cleanup.enter_context(fixture_database(args.port, args.pg_user, migrate=True))
        root = Path(cleanup.enter_context(TemporaryDirectory(prefix="vibirding-d3-review-")))
        engine = build_engine(url)
        cleanup.callback(engine.dispose)
        factory = build_session_factory(engine)
        blocked = AssertionError("Unexpected provider call")
        model = cleanup.enter_context(patch("vibirding.api.app.DeepSeekClient", side_effect=blocked))
        bird_id = cleanup.enter_context(patch.object(BirdIdTool, "identify", side_effect=blocked))
        taxonomy = cleanup.enter_context(patch.object(EbirdTaxonomyAdapter, "fetch_entries", side_effect=blocked))
        app = create_app(session_factory=factory, media_dir=root / "media")
        with TestClient(app) as client:
            ids = seed(client, factory)
            acceptance_backfill(client, factory, url, params, ids)
            acceptance_review(client, factory, ids)
        with serve(app, root / "vite.log") as base, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=args.chromium)
            try:
                for index, width in enumerate((1024, 736, 360), start=2):
                    seed_manual_pair(factory)
                    acceptance_browser(browser, base, width, 2 * index)
            finally:
                browser.close()
        assert model.call_count == bird_id.call_count == taxonomy.call_count == 0
    for group, expected in (("回填", 9), ("复核", 8), ("浏览器复核", 3)):
        assert RESULTS[group] == expected, RESULTS
        print(f"{group}: {RESULTS[group]}/{expected}")
    print("真实 provider 调用: 0")


if __name__ == "__main__":
    main()
