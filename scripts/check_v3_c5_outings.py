#!/usr/bin/env python
"""Offline T-14/T-08 through real HTTP, PostgreSQL and responsive Chromium views."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

from scripts.check_v2_frontend_acceptance import (
    BROWSER_WIDTHS, GREY, LAYOUT_EDGES, SWALLOW, FixedBirdIdentifier, jpeg, layout, serve, visual_spec,
)
from scripts.check_v3_c3_quick_memo import model_response
from scripts.check_v3_c4_memo_review import Checks
from scripts.db_test_support import temporary_schema
from vibirding.api.app import create_app
from vibirding.db.models import ObservationRow, PhotoRow, SessionRow
from vibirding.schemas import SpeciesCatalogEntry
from vibirding.services.memo_review import MemoReviewConfirmRequest
from vibirding.services.taxonomy import EbirdTaxonomyAdapter, TaxonomyService
from vibirding.tools.bird_id import BirdIdTool

OUTINGS = "/api/outings"
CONFIRMATIONS = "/api/memo-reviews/confirmations"
RECORDS = "/api/observations"
PLACE = "登户"
OTHER_PLACE = "三宅岛"
FIRST_DATE, SECOND_DATE, THIRD_DATE = ("2026-11-01", "2026-11-02", "2026-11-03")
ALIAS = "燕子"
PHOTO_FIXTURES = {
    "swallow-first.jpg": (jpeg("red"), SWALLOW),
    "swallow-second.jpg": (jpeg("blue"), SWALLOW),
    "retry-grey.jpg": (jpeg("green"), GREY),
    "unclaimed.jpg": (jpeg("orange"), SWALLOW),
}
SWALLOW_BODY = "一只家燕"
ALIAS_BODY = "两只燕子"
GREY_BODY = "一只灰喜鹊"


class MemoModel:
    def complete(self, messages, tools):
        assert tools[0]["name"] == "return_quick_memo"
        labels = {SWALLOW_BODY: SWALLOW[0], ALIAS_BODY: ALIAS, GREY_BODY: GREY[0]}
        return model_response(*[(labels[line], line) for line in messages[-1]["content"].splitlines()])


def payload(response, status=200):
    assert response.status_code == status, (response.request.url, response.status_code, response.text)
    return response.json()


def create(client, title, place, obs_date):
    request = {"outing_id": str(uuid4()), "title": title, "place": place, "obs_date": obs_date}
    return request, payload(client.post(OUTINGS, json=request), 201)


def get_outing(client, outing_id):
    return payload(client.get(f"{OUTINGS}/{outing_id}"))


def prepare(client, raw, outing_id, *media):
    preview = payload(client.post("/api/parse", json={
        "mode": "memo_review", "text": raw, "media_ids": [item["media_id"] for item in media],
        "reference_date": FIRST_DATE,
    }))
    assert preview["memo_status"] == "parsed" and preview["raw_text"] == raw
    return {
        "preview": preview, "observations": deepcopy(preview["draft_observations"]),
        "confirmed": True, "client_token": str(uuid4()), "outing_id": outing_id,
    }


def confirm(client, request):
    return payload(client.post(CONFIRMATIONS, json=request), 201)


def observation_ids(detail):
    return [row["observation_id"] for row in detail["observations"]]


def seed(client, factory, t14, t08):
    species = TaxonomyService(factory).import_entries([
        SpeciesCatalogEntry(
            taxonomy_source="fixture", taxonomy_key=key, canonical_chinese_name=label,
            scientific_name=scientific, aliases=[ALIAS] if label == SWALLOW[0] else [],
        )
        for label, scientific, key in (SWALLOW, GREY)
    ])
    swallow, grey = (str(row.id) for row in species)
    request, first = create(client, "登戸晨间", PLACE, FIRST_DATE)
    main = first["outing_id"]
    _, same_day = create(client, "登戸下午", PLACE, FIRST_DATE)
    _, next_day = create(client, "登戸隔日", PLACE, SECOND_DATE)
    _, other_place = create(client, "三宅岛出行", OTHER_PLACE, THIRD_DATE)
    t14("同日同地创建得到独立 ID，创建可重放且改字段被拒绝",
        main != same_day["outing_id"]
        and payload(client.post(OUTINGS, json={**request, "title": " 登戸晨间 "}), 201) == first
        and client.post(OUTINGS, json={**request, "title": "另一个名称"}).status_code == 409)
    listed = payload(client.get(OUTINGS))["items"]
    t14("经历列表已登记四个显式经历，空详情和未知 ID 有明确定义",
        listed == [other_place, next_day, same_day, first]
        and observation_ids(get_outing(client, main)) == []
        and client.get(f"{OUTINGS}/{uuid4()}").status_code == 404
        and client.get(f"{OUTINGS}/invalid").status_code == 422
        and client.post(OUTINGS, json={**request, "obs_date": "2026-02-30"}).status_code == 422)

    media = {
        name: payload(client.post("/api/media", files={"photo": (name, image, "image/jpeg")}), 201)
        for name, (image, _) in PHOTO_FIXTURES.items()
    }
    raw1 = f" \n{FIRST_DATE} {PLACE}\n{SWALLOW_BODY}\n{GREY_BODY}\n "
    raw2 = f"{FIRST_DATE} {PLACE}\n{ALIAS_BODY}"
    first_request = prepare(client, raw1, main, media["swallow-first.jpg"], media["retry-grey.jpg"], media["unclaimed.jpg"])
    first_request["observations"][0]["photo_ids"].remove(media["unclaimed.jpg"]["media_id"])
    first_request["observations"][1]["count"] = 2**31
    second_request = prepare(client, raw2, main, media["swallow-second.jpg"])
    second_request["observations"][0]["obs_date"] = None
    missing = {**first_request, "outing_id": str(uuid4())}
    t14("未知经历的确认整体回滚，同令牌可随后正常提交",
        client.post(CONFIRMATIONS, json=missing).status_code == 404
        and client.get(f"{CONFIRMATIONS}/{first_request['client_token']}").status_code == 404)
    batch1 = confirm(client, first_request)
    batch2 = confirm(client, second_request)
    t14("两篇 memo 两个确认批次与各自照片显式归入同趟，未认领附件独立",
        [len(batch1["created"]), len(batch1["failed"]), len(batch2["created"])] == [1, 1, 1]
        and [(memo["raw_text"], [(batch["session_id"], [photo["original_filename"] for photo in batch["photos"]])
                                for batch in memo["sessions"]]) for memo in get_outing(client, main)["memos"]]
        == [(raw1, [(batch1["session_id"], ["swallow-first.jpg"])]),
            (raw2, [(batch2["session_id"], ["swallow-second.jpg"])])])
    t14("确认同令牌重放原结果，变更经历冲突",
        confirm(client, first_request) == batch1
        and client.post(CONFIRMATIONS, json={**first_request, "outing_id": same_day["outing_id"]}).status_code == 409)
    continuation = {
        "client_token": str(uuid4()), "previous_token": first_request["client_token"],
        "confirmed": True, "observations": [{**first_request["observations"][1], "count": 1}],
    }
    t14("续办请求禁止另选经历",
        client.post(CONFIRMATIONS, json={**continuation, "outing_id": main}).status_code == 422)
    retry = confirm(client, continuation)
    detail = get_outing(client, main)
    t14("续办沿用 memo 并保留新旧批次、原文、照片与失败状态",
        [batch["session_id"] for batch in detail["memos"][0]["sessions"]] == [batch1["session_id"], retry["session_id"]]
        and detail["memos"][0]["sessions"][0]["status"] == "partial"
        and detail["memos"][0]["sessions"][1]["photos"][0]["media_id"] == media["retry-grey.jpg"]["media_id"]
        and payload(client.get(f"{CONFIRMATIONS}/{first_request['client_token']}"))["result"] == batch1)

    external = []
    for outing in (same_day, next_day, other_place):
        raw = f"{outing['obs_date']} {outing['place']}\n{SWALLOW_BODY}"
        written = confirm(client, prepare(client, raw, outing["outing_id"]))
        external.append(written["created"][0]["observation_id"])
    legacy = uuid4()
    with factory.begin() as session:
        session.add(ObservationRow(
            id=legacy, timestamp=datetime.now(timezone.utc), species="旧孤立燕记录",
            place=PLACE, obs_date=FIRST_DATE, raw_note="旧孤立原文", source="user",
        ))
        assert session.get(PhotoRow, UUID(media["unclaimed.jpg"]["media_id"])).session_id is None

    # Exercise legacy C4 token serialization with the old request shape and no outing.
    legacy_request = prepare(client, raw2, None)
    del legacy_request["outing_id"]
    legacy_request["observations"][0]["species_id"] = None
    legacy_batch = confirm(client, legacy_request)
    old_batch_observation = legacy_batch["created"][0]["observation_id"]
    old_payload = MemoReviewConfirmRequest.model_validate(legacy_request).model_dump(
        mode="json", exclude={"client_token", "outing_id"},
    )
    old_hash = sha256(json.dumps({"memo_review": old_payload}, sort_keys=True).encode()).hexdigest()
    with factory() as session:
        old_session_hash = session.get(SessionRow, UUID(legacy_batch["session_id"])).confirmation_hash
    t14("旧形状的批次及无 session 旧观测独立可查",
        old_session_hash == old_hash and confirm(client, {**legacy_request, "outing_id": None}) == legacy_batch
        and payload(client.get(f"{RECORDS}/{old_batch_observation}"))["session"]["session_id"] == legacy_batch["session_id"]
        and payload(client.get(f"{RECORDS}/{legacy}"))["session"] is None
        and observation_ids(get_outing(client, same_day["outing_id"])) == [external[0]])

    first_id = batch1["created"][0]["observation_id"]
    second_id = batch2["created"][0]["observation_id"]
    grey_id = retry["created"][0]["observation_id"]
    t08("经历详情精确返回本趟全部记录和各自批次",
        observation_ids(detail) == [grey_id, second_id, first_id]
        and [row["session_id"] for row in detail["observations"]] ==
        [retry["session_id"], batch2["session_id"], batch1["session_id"]])
    t08("两条同 ID 观测只计一个规范种，显示原始标签和未知观测日期",
        {row["species_id"]: row["canonical_chinese_name"] for row in detail["species"]} == {
            swallow: SWALLOW[0], grey: GREY[0],
        }
        and [row["species_label"] for row in detail["observations"] if row["species_id"] == swallow] == [ALIAS, SWALLOW[0]]
        and detail["observations"][1]["date_issue"] == "missing")

    # A valid catalog ID under review stays visible as an observation and is excluded from the rollup.
    with factory.begin() as session:
        pending = session.get(ObservationRow, UUID(grey_id))
        pending.identity_status = "pending_review"
    after_review = get_outing(client, main)
    t08("待复核的规范 ID 不计种，观测仍可逐条回看",
        observation_ids(after_review) == [grey_id, second_id, first_id]
        and after_review["species"] == [{"species_id": swallow, "canonical_chinese_name": SWALLOW[0]}])

    expected = {
        first_id: (FIRST_DATE, PLACE), second_id: (None, PLACE),
        external[0]: (FIRST_DATE, PLACE), external[1]: (SECOND_DATE, PLACE), external[2]: (THIRD_DATE, OTHER_PLACE),
    }
    listed = payload(client.get(RECORDS, params={"species_id": swallow}))["items"]
    t08("既有规范 ID 筛选跨经历命中两地三日和未知日期，逐条详情一致",
        {row["observation_id"]: (row["obs_date"], row["place"]) for row in listed} == expected
        and all((r["obs_date"], r["place"]) == values for record_id, values in expected.items()
                for r in [payload(client.get(f"{RECORDS}/{record_id}"))]))
    t14("每批照片 URL 可打开原件，逐条记录链接仍用既有详情",
        all(client.get(item["url"]).content == PHOTO_FIXTURES[item["original_filename"]][0]
            and set(item) == {"media_id", "url", "original_filename", "mime_type", "size_bytes"}
            for memo in detail["memos"] for batch in memo["sessions"] for item in batch["photos"])
        and payload(client.get(f"{RECORDS}/{first_id}"))["photos"][0]["media_id"] == media["swallow-first.jpg"]["media_id"])
    t14("删除观测保留原确认批次与批次照片",
        client.delete(f"{RECORDS}/{grey_id}").status_code == 204
        and grey_id not in observation_ids(get_outing(client, main))
        and get_outing(client, main)["memos"][0]["sessions"][1]["photos"][0]["media_id"] == media["retry-grey.jpg"]["media_id"])
    return main, swallow, expected, str(legacy)


def outing_layout(page, stage, grid, controls, *, fields=False):
    viewport = page.viewport_size
    widths = (viewport["width"],)
    if viewport["width"] == BROWSER_WIDTHS[0]:
        widths += LAYOUT_EDGES
    grids = [(grid, 850)]
    if fields:
        grids.append((".outing-create__fields", 560))
    try:
        for width in widths:
            page.set_viewport_size({**viewport, "width": width})
            label = f"{stage} {width}px"
            layout(page, label, *controls)
            issues = []
            visual_spec(page, issues, label)
            assert not issues, issues
            for selector, breakpoint in grids:
                columns = page.locator(selector).evaluate(
                    "(el) => getComputedStyle(el).gridTemplateColumns.split(' ').length"
                )
                assert columns == (2 if width > breakpoint else 1), (label, selector, columns)
    finally:
        page.set_viewport_size(viewport)


def browser_flow(browser, base, client, fixture, width, t14, t08):
    main, swallow, expected, legacy = fixture
    mobile = width <= 560
    context = browser.new_context(viewport={"width": width, "height": 900}, has_touch=mobile)

    def activate(locator):
        if mobile:
            locator.tap()
        else:
            locator.click()

    try:
        page = context.new_page()
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(f"{base}/") else route.abort())
        page.goto(base)
        nav = page.get_by_role("navigation").get_by_role("link", name="经历", exact=True)
        activate(nav)
        main_link = page.get_by_role("link", name="登戸晨间", exact=True)
        outing_layout(page, "经历列表与创建表单", ".outing-index", (main_link,), fields=True)
        activate(main_link)
        page.reload()
        expect(page.get_by_role("heading", name="登戸晨间")).to_be_visible()
        view = page.get_by_text("查看原文", exact=False)
        expect(view).to_have_count(2)
        view.nth(0).click()
        view.nth(1).click()
        expect(page.locator(".outing-memo__text").nth(0)).to_contain_text(SWALLOW_BODY)
        expect(page.locator(".outing-memo__text").nth(1)).to_contain_text(ALIAS_BODY)
        photos = page.get_by_role("link", name="查看原图：", exact=False)
        expect(photos).to_have_count(3)
        outing_layout(page, "经历详情", ".outing-content", (photos.first,))
        with page.expect_popup() as popup:
            photos.first.click()
        popup.value.wait_for_load_state()
        assert "/media/" in popup.value.url
        popup.value.close()
        t14(f"{width}px 深链、两篇原文及批次原图可打开", True)

        species = page.get_by_role("list", name="本次物种").get_by_role("link", name=SWALLOW[0])
        layout(page, "本次物种", species)
        species.click()
        assert f"species_id={swallow}" in page.url
        rows = page.locator(".observation-row")
        expect(rows).to_have_count(len(expected))
        expect(rows.filter(has_text="日期未知")).to_have_count(1)
        for index, (record_id, (obs_date, place)) in enumerate(reversed(list(expected.items()))):
            row = rows.nth(index)
            expect(row).to_contain_text(obs_date or "日期未知")
            expect(row).to_contain_text(place)
            row.click()
            expect(page.get_by_role("heading", name="记录详情")).to_be_visible()
            assert f"observation_id={record_id}" in page.url
            facts = page.locator(".detail-facts")
            expect(facts).to_contain_text(obs_date or "日期未知")
            expect(facts).to_contain_text(place)
            page.go_back()
        t08(f"{width}px 物种链接回查所有记录，逐条打开并核对日期、地点及未知日期", True)

        page.goto(f"{base}/observations?observation_id={legacy}")
        expect(page.get_by_text("旧孤立原文", exact=True)).to_be_visible()
        expect(page.get_by_text("这是一条没有 v2 批次信息的旧记录。", exact=True)).to_be_visible()
        page.goto(f"{base}/outings")
        title = f"浏览器经历 {width} " + "同地长名称" * 12
        page.get_by_label("经历名称").fill(title)
        page.get_by_label("地点").fill(PLACE)
        page.get_by_label("出行日期").fill(FIRST_DATE)
        submit = page.get_by_role("button", name="创建经历")
        layout(page, "创建经历", submit)
        with page.expect_response(lambda response: response.url.endswith(OUTINGS) and response.request.method == "POST") as created:
            activate(submit)
        assert created.value.status == 201
        outing_id = created.value.json()["outing_id"]
        expect(page.get_by_role("heading", name=title)).to_be_visible()
        page.get_by_role("navigation").get_by_role("link", name="记一笔", exact=True).click()
        page.locator("#observation-note").fill(f"{FIRST_DATE} {PLACE}\n{GREY_BODY}")
        page.get_by_role("button", name="整理备忘并核对来源").click()
        picker = page.get_by_label("归入经历")
        expect(picker.locator(f'option[value="{outing_id}"]')).to_have_count(1)
        outing_layout(page, "确认时选择经历", ".confirm-bar--outing", (picker,))
        picker.select_option(outing_id)
        activate(page.get_by_role("button", name="确认写入 1 条", exact=True))
        expect(page.get_by_role("heading", name="全部写入完成")).to_be_visible()
        assert len(get_outing(client, outing_id)["memos"]) == 1
        assert len(get_outing(client, outing_id)["observations"]) == 1
        t14(f"{width}px 创建经历、确认时选择并读回，旧孤立观测可独立打开", True)
    finally:
        context.close()


def main():
    t14, t08 = Checks("T-14 API"), Checks("T-08 API")
    t14_browser, t08_browser = Checks("T-14 浏览器"), Checks("T-08 浏览器")
    forbidden = AssertionError("Real providers are forbidden")
    with (
        patch("vibirding.api.app.DeepSeekClient", return_value=MemoModel()),
        patch("vibirding.llm.deepseek_client.OpenAI", side_effect=forbidden) as deepseek,
        patch.object(BirdIdTool, "identify", side_effect=forbidden) as real_recognition,
        patch.object(EbirdTaxonomyAdapter, "fetch_entries", side_effect=forbidden) as ebird,
        patch("vibirding.api.app.BirdIdTool", return_value=FixedBirdIdentifier(dict(PHOTO_FIXTURES.values()))),
        TemporaryDirectory(prefix="vibirding-c5-") as temporary,
        temporary_schema("v3_c5_outings") as factory,
    ):
        root = Path(temporary)
        app = create_app(session_factory=factory, media_dir=root / "media")
        with serve(app, root / "vite.log") as base, httpx.Client(base_url=base, trust_env=False, timeout=10) as client:
            fixture = seed(client, factory, t14, t08)
            t14.report()
            t08.report()
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                try:
                    for width in BROWSER_WIDTHS:
                        browser_flow(browser, base, client, fixture, width, t14_browser, t08_browser)
                finally:
                    browser.close()
        t14_browser.report()
        t08_browser.report()
        deepseek.assert_not_called()
        real_recognition.assert_not_called()
        ebird.assert_not_called()
    print("真实 provider 调用 0", flush=True)


if __name__ == "__main__":
    main()
