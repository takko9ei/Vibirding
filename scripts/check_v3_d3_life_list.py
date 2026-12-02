#!/usr/bin/env python
"""Verify D3 with synthetic data on disposable loopback PostgreSQL and Chromium."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import select, text

from check_v2_db import legacy_snapshot
from check_v2_frontend_acceptance import jpeg, serve
from check_v3_b4_backup import database_state, fixture_database, media_state, run_cli
from vibirding.api.app import create_app
from vibirding.db.models import ObservationRow, SpeciesRow
from vibirding.db.session import build_engine, build_session_factory
from vibirding.services.batch import BatchWriteService
from vibirding.services.media import MediaStorageService
from vibirding.services.taxonomy import EbirdTaxonomyAdapter
from vibirding.tools.bird_id import BirdIdTool

ROOT = Path(__file__).resolve().parents[1]
MOMENT = datetime(2026, 11, 1, tzinfo=timezone.utc)
A, B, STALE = (uuid4() for _ in range(3))
LEGACY_LINKED, LEGACY_BAD_DATE, LEGACY_FREE = (uuid4() for _ in range(3))
SESSION = uuid4()
LEGACY_STATUSES = {
    LEGACY_LINKED: "pending_review", LEGACY_BAD_DATE: "pending_review", LEGACY_FREE: "unmapped",
}
RESULTS: Counter[str] = Counter()


def check(group, description, condition):
    assert condition, f"{group} {description}"
    RESULTS[group] += 1
    print(f"[PASS] {group} {description}", flush=True)


def migrate(url, revision, operation="upgrade"):
    result = subprocess.run(
        [sys.executable, "-m", "alembic", operation, revision], cwd=ROOT,
        env={**os.environ, "DATABASE_URL": url}, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr


def seed_legacy(engine, media):
    picture = jpeg("purple")
    factory = build_session_factory(engine)
    stored = MediaStorageService(factory, media).store(BytesIO(picture), "旧原件.jpg", "image/jpeg")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO species (id, canonical_chinese_name, scientific_name, taxonomy_source, taxonomy_key) "
            "VALUES (:a, '灰喜鹊', 'Cyanopica cyanus', 'ebird', 'synthetic-a'), "
            "(:b, '普通鸬鹚', 'Phalacrocorax carbo', 'ebird', 'synthetic-b')"
        ), {"a": A, "b": B})
        connection.execute(text(
            "INSERT INTO sessions (id, created_at, raw_text, status) "
            "VALUES (:id, :moment, '合成整篇旧笔记', 'completed')"
        ), {"id": SESSION, "moment": MOMENT})
        rows = [
            (LEGACY_LINKED, A, "历史别名", "1990-01-01"),
            (LEGACY_BAD_DATE, A, "旧非法日期标签", "2023-02-29"),
            (LEGACY_FREE, None, "无法映射的旧标签", "2010-01-01"),
        ]
        connection.execute(text(
            "INSERT INTO observations (id, timestamp, species_id, species, obs_date, session_id, raw_note, source) "
            "VALUES (:id, :moment, :species_id, :label, :date, :session, :note, 'fixture')"
        ), [
            {"id": oid, "moment": MOMENT, "species_id": sid, "label": label, "date": day,
             "session": SESSION, "note": f"合成原文\n{label}"}
            for oid, sid, label, day in rows
        ])
        connection.execute(text(
            "UPDATE photos SET species_id = :a, session_id = :session, "
            "observation_id = :observation WHERE id = :uploaded"
        ), {"a": A, "session": SESSION, "observation": LEGACY_LINKED,
            "uploaded": stored.photo_id})
    return picture


def migration_and_backup(source, target, root, b4_source):
    legacy_tables = ("alembic_version", "observations", "photos", "sessions", "species")
    source_url, source_params = source
    target_url, target_params = target
    source_media, target_media = root / "old-media", root / "restored-media"
    bundle = root / "b4-0004.gpg"
    migrate(source_url, "0004")
    source_engine = build_engine(source_url)
    target_engine = build_engine(target_url)
    try:
        picture = seed_legacy(source_engine, source_media)
        original = legacy_snapshot(source_engine)
        status, output = run_cli("export", bundle, source_url, source_media, source=b4_source)
        check("迁移/备份", "B4 0004 原 CLI 导出格式 1 加密包", status == 0 and bundle.is_file())

        status, output = run_cli("restore", bundle, target_url, target_media)
        with target_engine.connect() as connection:
            empty = connection.scalar(text("SELECT to_regclass('public.observations')")) is None
        check("迁移/备份", "D3 CLI 明确拒绝旧包直读，目标库和媒体未写入",
              status == 1 and "Alembic 版本" in output and empty and not target_media.exists())

        status, output = run_cli("restore", bundle, target_url, target_media, source=b4_source)
        check("迁移/备份", "B4 CLI 原样恢复所有表、序号、UUID 和原件字节",
              status == 0 and database_state(target_params, legacy_tables) == database_state(source_params, legacy_tables)
              and media_state(target_media) == media_state(source_media)
              and [path.read_bytes() for path in target_media.iterdir()] == [picture])

        migrate(target_url, "0005")
        with target_engine.connect() as connection:
            statuses = dict(connection.execute(text("SELECT id, identity_status FROM observations")).all())
        check("迁移/备份", "恢复库升级 0005 后旧行按 ID 分类，原字段、关系与媒体字节一致",
              statuses == LEGACY_STATUSES and legacy_snapshot(target_engine) == original
              and media_state(target_media) == media_state(source_media))

        migrate(target_url, "0004", "downgrade")
        check("迁移/备份", "0005 回滚后四张业务表及媒体仍与 0004 源库逐项相同",
              database_state(target_params, legacy_tables) == database_state(source_params, legacy_tables)
              and media_state(target_media) == media_state(source_media))
        migrate(target_url, "head")
    finally:
        target_engine.dispose()
        source_engine.dispose()


def draft(key, species_id, label, date, *, flags=()):
    return {
        "client_draft_id": key, "species_id": str(species_id) if species_id else None,
        "species_label": label, "obs_date": date, "raw_note": f"合成原始观测 · {label}",
        "place": "合成地点", "source": "fixture", "flags": list(flags),
        "needs_confirmation": bool(flags),
    }


def confirm(client, *drafts):
    payload = {"confirmed": True, "text": "合成确认批次", "media_ids": [], "observations": list(drafts)}
    response = client.post("/api/observations", json=payload)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["failed"] == [] and len(result["created"]) == len(drafts), result
    return {item["client_draft_id"]: item["observation_id"] for item in result["created"]}


def get(client, path):
    response = client.get(path)
    assert response.status_code == 200, response.text
    return response.json()


def observation_ids(items):
    return [item["observation_id"] for item in items]


def acceptance_api(client, factory):
    check("T-16", "迁移后的旧记录在有新确认前贡献 0 种", get(client, "/api/life-list")["species_count"] == 0)
    ids = confirm(
        client, draft("newer", A, "灰喜鹊", "2024-05-04"),
        draft("tie", A, "长尾鹊", "2024-05-04", flags=("uncertain",)),
        draft("missing", B, "鸬鹚缺日期", None),
        draft("invalid", B, "鸬鹚坏日期", "2024-02-30"),
        draft("week", B, "鸬鹚周日期", "2024-W01-1"),
        draft("blank", B, "鸬鹚空白日期", "  "),
        draft("unresolved", STALE, "名录已失效的提交标签", "2014-01-01"),
        draft("free", None, "无法映射的新标签", None),
    )
    before = get(client, f"/api/life-list/{A}")["species"]
    ids.update(confirm(
        client, draft("older", A, "蓝鹊俗名", "2020-05-04"),
        draft("timestamp_tie", A, "蓝鹊俗名", "2024-05-04"),
    ))
    with factory.begin() as session:
        # The last inserted record has an earlier saved timestamp on the tied date.
        session.get(ObservationRow, UUID(ids["timestamp_tie"])).timestamp = datetime(
            2026, 10, 31, tzinfo=timezone.utc,
        )

    overview = get(client, "/api/life-list")
    items = {item["species_id"]: item for item in overview["items"]}
    first = items[str(A)]["first_seen"]
    last = items[str(A)]["last_seen"]
    drill = get(client, f"/api/life-list/{A}")
    check("T-15", "清单为 2 种，规范名称来自名录，灰喜鹊的 4 条观测归为 1 种",
          overview["species_count"] == 2 and set(items) == {str(A), str(B)}
          and items[str(A)]["canonical_chinese_name"] == "灰喜鹊" and items[str(A)]["observation_count"] == 4)
    check("T-15", "后补的 2020-05-04 替换原 2024-05-04 首见",
          before["first_seen"]["observation_id"] == ids["newer"]
          and (first["observation_id"], first["obs_date"]) == (ids["older"], "2020-05-04"))
    check("T-15", "最近是 2024-05-04，按时间戳及插入序号取并列尾项",
          (last["observation_id"], last["obs_date"]) == (ids["tie"], "2024-05-04"))
    check("T-15", "钻取依次返回较老观测、较早时间戳、同时间戳的先后记录；三种标签原样",
          observation_ids(drill["observations"]) == [ids[k] for k in ("older", "timestamp_tie", "newer", "tie")]
          and [entry["species_label"] for entry in drill["observations"]] == ["蓝鹊俗名", "蓝鹊俗名", "灰喜鹊", "长尾鹊"]
          and all(entry["species_id"] == str(A) for entry in drill["observations"]))
    check("T-15", "钻取摘要等于清单种项，未知 UUID 404、非法 UUID 422",
          drill["species"] == items[str(A)]
          and client.get(f"/api/life-list/{STALE}").status_code == 404
          and client.get("/api/life-list/invalid").status_code == 422)

    pending = {item["observation_id"]: item for item in overview["pending_review"]}
    check("T-16", "同 ID 的旧有效/非法日期观测待复核，仍能用 C1 ID 谓词查回",
          set(pending) == {str(LEGACY_LINKED), str(LEGACY_BAD_DATE), ids["unresolved"]}
          and all(pending[str(oid)]["species_id"] == str(A) for oid in (LEGACY_LINKED, LEGACY_BAD_DATE))
          and set(observation_ids(get(client, f"/api/observations?species_id={A}")["items"]))
          == {*observation_ids(drill["observations"]), str(LEGACY_LINKED), str(LEGACY_BAD_DATE)})
    check("T-16", "新确认写入：可解析 ID 确认，失效 ID 待复核且原 UUID 保留，空 ID 无法映射",
          all(item["identity_status"] == "confirmed" for item in drill["observations"])
          and pending[ids["unresolved"]]["identity_status"] == "pending_review"
          and pending[ids["unresolved"]]["unresolved_species_id"] == str(STALE)
          and pending[ids["unresolved"]]["species_id"] is None
          and set(observation_ids(overview["unmapped"])) == {str(LEGACY_FREE), ids["free"]}
          and all(item["identity_status"] == "unmapped" for item in overview["unmapped"]))
    check("T-16", "三个未知分组保留原标签，独立识别空白、缺失、坏闰日及非标准 ISO 周日期",
          {item["observation_id"]: item["date_issue"] for item in overview["unknown_dates"]} == {
              ids["missing"]: "missing", ids["blank"]: "missing", ids["free"]: "missing",
              ids["invalid"]: "invalid", ids["week"]: "invalid", str(LEGACY_BAD_DATE): "invalid",
          } and pending[str(LEGACY_BAD_DATE)]["species_label"] == "旧非法日期标签"
          and pending[str(LEGACY_BAD_DATE)]["obs_date"] == "2023-02-29")
    no_dates = get(client, f"/api/life-list/{B}")
    check("T-16", "普通鸬鹚贡献第二种，4 条未知日期观测均可钻取，首见和最近均空",
          no_dates["species"] == items[str(B)] and no_dates["species"]["observation_count"] == 4
          and no_dates["species"]["first_seen"] is None and no_dates["species"]["last_seen"] is None
          and observation_ids(no_dates["observations"]) == [ids[k] for k in ("missing", "invalid", "week", "blank")])
    return ids


def acceptance_browser(browser, base, ids, width):
    mobile = width == 360
    with browser.new_context(viewport={"width": width, "height": 700}, has_touch=mobile) as context:
        context.route("**/*", lambda route: (
            route.continue_() if route.request.url.startswith(f"{base}/") else route.abort()
        ))
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base)
        page.get_by_role("link", name="生涯清单", exact=True).click()
        expect(page.get_by_role("heading", name="已确认物种 · 2 种")).to_be_visible()
        species = page.get_by_role("link", name="灰喜鹊", exact=True)
        species.scroll_into_view_if_needed()
        starting_scroll = page.evaluate("window.scrollY")
        if mobile:
            species.tap()
        else:
            species.press("Enter")
        url = f"{base}/life-list?species_id={A}"
        expect(page).to_have_url(url)
        expect(page.get_by_role("heading", name="全部观测 · 4 条")).to_be_visible()
        rows = page.locator(".life-list__sightings li > a")
        expect(rows).to_have_text(["蓝鹊俗名", "蓝鹊俗名", "灰喜鹊", "长尾鹊"])
        expect(page.get_by_role("link", name="2020-05-04")).to_have_attribute(
            "href", f"/observations?observation_id={ids['older']}",
        )
        expect(page.get_by_role("link", name="2024-05-04")).to_have_attribute(
            "href", f"/observations?observation_id={ids['tie']}",
        )
        page.go_back()
        expect(species).to_be_focused()
        assert abs(page.evaluate("window.scrollY") - starting_scroll) <= 1
        page.goto(url)
        expect(page.get_by_role("heading", name="灰喜鹊")).to_be_visible()
        page.get_by_role("link", name="返回生涯清单").click()
        expect(page).to_have_url(f"{url}&view=list")
        expect(species).to_be_focused()
        check("T-15", f"{width}px 三种标签、首见/最近链接、深链、返回定位及浏览器回退", True)

        pending = page.get_by_role("region", name="身份待复核 · 3 条")
        expect(pending.get_by_text("这些记录不计种，也不参与首见和最近。", exact=False)).to_be_visible()
        expect(pending.get_by_text(str(STALE), exact=False)).to_be_visible()
        expect(pending.get_by_role("link", name="历史别名")).to_have_attribute(
            "href", f"/observations?observation_id={LEGACY_LINKED}",
        )
        unmapped = page.get_by_role("region", name="无法映射 · 2 条")
        expect(unmapped.get_by_text("没有规范物种 ID。", exact=False)).to_be_visible()
        expect(unmapped.get_by_role("link", name="无法映射的旧标签")).to_be_visible()
        dates = page.get_by_role("region", name="缺少或无效日期 · 6 条")
        expect(dates.get_by_text("日期无效（2023-02-29）")).to_be_visible()
        expect(dates.get_by_text("缺少观测日期", exact=False)).to_have_count(3)
        expect(dates.get_by_text("身份已确认，仍计入种数。")).to_have_count(4)
        expect(dates.get_by_text("身份待复核，不计种。")).to_have_count(1)
        expect(dates.get_by_text("无法映射到规范物种，不计种。")).to_have_count(1)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("link", name="普通鸬鹚", exact=True).click()
        expect(page.get_by_role("heading", name="全部观测 · 4 条")).to_be_visible()
        expect(page.get_by_text("暂无有效日期")).to_have_count(2)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("link", name="鸬鹚缺日期").click()
        expect(page).to_have_url(f"{base}/observations?observation_id={ids['missing']}")
        expect(page.get_by_text("合成原始观测 · 鸬鹚缺日期", exact=True)).to_be_visible()
        check("T-16", f"{width}px 三个分组说明、无日期钻取、原记录和页面无横向溢出", not errors)


def write_and_read_edges(client, factory, ids):
    before = get(client, f"/api/life-list/{A}")
    mixed = confirm(client, draft("mixed_date", A, "灰喜鹊缺日期", None))["mixed_date"]
    after = get(client, f"/api/life-list/{A}")
    check("T-16", "同种混有有效和缺失日期时，全部观测保留，首见和最近不受影响",
          after["species"]["first_seen"] == before["species"]["first_seen"]
          and after["species"]["last_seen"] == before["species"]["last_seen"]
          and observation_ids(after["observations"]) == [*observation_ids(before["observations"]), mixed])

    def edit(key, version, **changes):
        response = client.patch(f"/api/observations/{ids[key]}", json={"version": version, **changes})
        assert response.status_code == 200, response.text

    edit("newer", 1, place="修改地点")
    edit("tie", 1, species_id=str(A))
    edit("timestamp_tie", 1, species_id=str(B))
    edit("older", 1, species_label="改成自由标签")
    with factory() as session:
        statuses = {
            str(row.id): row.identity_status for row in session.scalars(select(ObservationRow))
        }
    check("T-16", "非身份编辑及相同 ID 保留确认，换 ID 待复核，改为自由标签归无法映射",
          [statuses[ids[key]] for key in ("newer", "tie", "timestamp_tie", "older")]
          == ["confirmed", "confirmed", "pending_review", "unmapped"])

    with factory.begin() as session:
        session.delete(session.get(SpeciesRow, B))
        session.add(SpeciesRow(
            id=STALE, taxonomy_source="ebird", taxonomy_key="synthetic-stale",
            canonical_chinese_name="恢复名录的物种",
        ))
    overview = get(client, "/api/life-list")
    check("T-16", "名录关系失效或后来恢复均不会使未确认关系计种",
          overview["species_count"] == 1
          and {ids["missing"], ids["unresolved"]} <= set(observation_ids(overview["pending_review"]))
          and client.get(f"/api/life-list/{B}").status_code == 404
          and client.get(f"/api/life-list/{STALE}").status_code == 404)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-port", type=int, required=True)
    parser.add_argument("--target-port", type=int, required=True)
    parser.add_argument("--pg-user", default="vibirding")
    parser.add_argument("--b4-source", type=Path, required=True, help="Export or checkout of B4 at 1821d36")
    parser.add_argument("--chromium", help="Path to a local Chromium binary")
    args = parser.parse_args()
    b4_source = args.b4_source.resolve()
    if args.source_port == args.target_port or not (b4_source / "scripts/backup.py").is_file():
        parser.error("Use two separate disposable instances and an existing B4 source tree")

    with ExitStack() as cleanup:
        root = Path(cleanup.enter_context(TemporaryDirectory(prefix="vibirding-d3-")))
        source = cleanup.enter_context(fixture_database(args.source_port, args.pg_user))
        target = cleanup.enter_context(fixture_database(args.target_port, args.pg_user))
        migration_and_backup(source, target, root, b4_source)
        engine = build_engine(target[0])
        cleanup.callback(engine.dispose)
        factory = build_session_factory(engine)
        blocked = AssertionError("Unexpected provider call")
        model = cleanup.enter_context(patch("vibirding.api.app.DeepSeekClient", side_effect=blocked))
        bird_id = cleanup.enter_context(patch.object(BirdIdTool, "identify", side_effect=blocked))
        taxonomy = cleanup.enter_context(patch.object(EbirdTaxonomyAdapter, "fetch_entries", side_effect=blocked))
        app = create_app(
            session_factory=factory, media_dir=root / "restored-media",
            batch_service=BatchWriteService(factory, now=lambda: MOMENT),
        )
        with TestClient(app) as client:
            ids = acceptance_api(client, factory)
            with serve(app, root / "vite.log") as base, sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=args.chromium)
                try:
                    for width in (1024, 736, 360):
                        acceptance_browser(browser, base, ids, width)
                finally:
                    browser.close()
            write_and_read_edges(client, factory, ids)
        assert model.call_count == bird_id.call_count == taxonomy.call_count == 0
    for group, expected in (("T-15", 8), ("T-16", 11), ("迁移/备份", 5)):
        assert RESULTS[group] == expected, RESULTS
        print(f"{group}: {RESULTS[group]}/{expected}")
    print("真实 provider 调用: 0")


if __name__ == "__main__":
    main()
