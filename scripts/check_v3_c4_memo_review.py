#!/usr/bin/env python
"""T-03/T-04 via offline providers, real loopback HTTP, PostgreSQL, and Chromium."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import select
from starlette.datastructures import Headers, MutableHeaders

from scripts.check_v2_frontend_acceptance import GREY, SWALLOW, button, counts, focus, jpeg, layout, serve
from scripts.check_v3_c3_quick_memo import model_response
from scripts.db_test_support import temporary_schema
from vibirding.api.app import create_app
from vibirding.db.models import ObservationRow, PhotoRow
from vibirding.db.repository import SessionRepository
from vibirding.schemas import BirdIdCandidate, BirdIdResult, ModelResponse, SpeciesCatalogEntry
from vibirding.services.quick_memo import QuickMemoParser
from vibirding.services.taxonomy import EbirdTaxonomyAdapter, TaxonomyService
from vibirding.tools.bird_id import BirdIdTool

PATH = "/api/memo-reviews/confirmations"
REFERENCE = "2026-12-01"
CORMORANT = ("普通鸬鹚", "Phalacrocorax carbo", "grecor")
ENTRIES = (
    (GREY[0], "两只灰喜鹊落在枝头🪶"),
    (GREY[0], "一只灰喜鹊"),
    (SWALLOW[0], "许多家燕"),
)
RAW = " \n昨天 登戸 早8-12\n" + "\n".join(excerpt for _, excerpt in ENTRIES) + "\n "
FILES = (
    ("ambiguous.jpg", jpeg("blue"), GREY),
    ("matched.jpg", jpeg("red"), SWALLOW),
    ("unknown.jpg", jpeg("green"), None),
    ("generated.jpg", jpeg("orange"), CORMORANT),
)
TRUNCATE = "x-c4-fixture-truncate"


class Checks:
    def __init__(self, name):
        self.name = name
        self.passed = 0
        self.total = 0

    def __call__(self, description, passed):
        self.total += 1
        if passed:
            self.passed += 1
        print(f"[{'PASS' if passed else 'FAIL'}] {self.name} {description}", flush=True)
        assert passed, description

    def report(self):
        print(f"{self.name} {self.passed}/{self.total}", flush=True)


class FixedMemoModel:
    def complete(self, messages, tools):
        assert tools[0]["name"] == "return_quick_memo"
        assert messages[-1]["content"] == "\n".join(excerpt for _, excerpt in ENTRIES)
        return model_response(*ENTRIES)


def identify(path):
    fixture = {image: species for _, image, species in FILES}[Path(path).read_bytes()]
    if fixture is None:
        return BirdIdResult(status="unrecognized", message="未识别到鸟种。")
    label, scientific_name, key = fixture
    return BirdIdResult(status="identified", targets=[[
        BirdIdCandidate(
            species_label=label, scientific_name=scientific_name, confidence=98,
            provider_candidate_id=key,
        ),
    ]])


def truncate_committed_response(app):
    async def wrapped(scope, receive, send):
        if (
            scope["type"] != "http"
            or scope["path"] != PATH
            or Headers(scope=scope).get(TRUNCATE) != "1"
        ):
            await app(scope, receive, send)
            return

        response_start = None

        async def send_truncated(event):
            nonlocal response_start
            if event["type"] == "http.response.start":
                response_start = event
                return
            assert response_start is not None and response_start["status"] == 201
            assert event["type"] == "http.response.body" and not event.get("more_body")
            content = event["body"][: len(event["body"]) // 2]
            MutableHeaders(scope=response_start)["content-length"] = str(len(content))
            await send(response_start)
            await send({**event, "body": content})

        await app(scope, receive, send_truncated)

    return wrapped


def seed(factory):
    records = TaxonomyService(factory).import_entries([
        SpeciesCatalogEntry(
            canonical_chinese_name=label, scientific_name=scientific_name,
            taxonomy_source="ebird", taxonomy_key=key,
        ) for label, scientific_name, key in (GREY, SWALLOW, CORMORANT)
    ])
    return {row.canonical_chinese_name: str(row.id) for row in records}


def response_json(response, status=200):
    assert response.status_code == status, (response.status_code, response.text)
    return response.json()


def current_photos(factory):
    with factory() as session:
        return {
            str(photo.id): (str(photo.session_id), str(photo.observation_id))
            for photo in session.scalars(select(PhotoRow))
        }


def api_review(client, factory, names, check):
    media = [
        response_json(client.post("/api/media", files={"photo": (name, image, "image/jpeg")}), 201)
        for name, image, _ in FILES
    ]
    ids = [photo["media_id"] for photo in media]
    payload = {"mode": "memo_review", "text": RAW, "media_ids": ids, "reference_date": REFERENCE}
    preview = response_json(client.post("/api/parse", json=payload))
    check("未知媒体返回 404", client.post("/api/parse", json={**payload, "media_ids": [str(uuid4())]}).status_code == 404)
    check("固定东京锚点解析昨天、别名地点和时段", preview["trip"] == {
        "place": "登户", "obs_date": "2026-11-30", "time_of_day": "08:00–12:00",
        "timezone": "Asia/Tokyo", "reference_date": REFERENCE,
    })
    drafts = preview["draft_observations"]
    check("同地的两种、同种的两条候选及照片生成候选", [draft["species_id"] for draft in drafts]
          == [names[label] for label, _ in ENTRIES] + [names[CORMORANT[0]]])
    check("逐图匹配、歧义、不明、自动草稿及顺序", [
        (photo["photo_id"], photo["status"], photo["client_draft_id"]) for photo in preview["photos"]
    ] == [
        (ids[0], "ambiguous", None), (ids[1], "matched", "draft-3"),
        (ids[2], "unrecognized", None), (ids[3], "unmatched", "photo-draft-1"),
    ])
    check("候选置信度、歧义提示和待确认标记可见",
          preview["photos"][0]["confidence"] == 98 and "draft-1、draft-2" in preview["photos"][0]["warning"]
          and preview["photos"][2]["warning"] == "未识别到鸟种。"
          and drafts[2]["needs_confirmation"] and drafts[3]["needs_confirmation"])

    def excerpts(ranges):
        return {key: RAW[span["start"]:span["end"]] for key, span in ranges.items()}

    check("码位范围还原逐条原文及共享上下文",
          preview["raw_text"] == RAW and list(excerpts(preview["excerpts"]).values()) == [raw for _, raw in ENTRIES]
          and excerpts(preview["context_sources"]) == {
              "obs_date": "昨天", "place": "登戸", "time_of_day": "早8-12",
          })
    working = deepcopy(drafts)
    working[0].update(
        species_label=SWALLOW[0], species_id=names[SWALLOW[0]], obs_date="2026-11-29",
        place="编辑后的河岸", raw_note="编辑过的备注", photo_ids=[ids[1]],
    )
    working[2]["photo_ids"] = []
    check("编辑日期、地点、物种、片段与照片后仍可回溯",
          working[0]["client_draft_id"] == drafts[0]["client_draft_id"] and working[0] != drafts[0]
          and excerpts(preview["excerpts"])[working[0]["client_draft_id"]] == ENTRIES[0][1]
          and preview["photos"][1]["client_draft_id"] == "draft-3")
    check("整理及工作稿编辑零写入", counts(factory) == (0, 0, 4)
          and set(current_photos(factory).values()) == {("None", "None")})
    with patch.object(FixedMemoModel, "complete", return_value=ModelResponse(stop_reason="end_turn")):
        unparsed = response_json(client.post("/api/parse", json=payload))
    check("结构降级保留原文和附件并停止候选组装",
          unparsed["memo_status"] == "unparsed" and unparsed["raw_text"] == RAW
          and unparsed["media_ids"] == ids and unparsed["warnings"]
          and not unparsed["draft_observations"] and not unparsed["photos"]
          and counts(factory) == (0, 0, 4))
    return preview, working, ids


def api_confirmation(base, client, factory, preview, working, ids, check):
    working[2].update(photo_ids=[ids[2]], count=2**31)
    token = str(uuid4())
    location = f"{PATH}/{token}"
    request = {"confirmed": True, "client_token": token, "observations": working, "preview": preview}
    check("无确认、工作稿集合不符和错误来源均不写入",
          client.post(PATH, json={**request, "confirmed": False}).status_code == 400
          and client.post(PATH, json={**request, "observations": working[:1]}).status_code == 400
          and client.post(PATH, json={**request, "preview": {**preview, "raw_text": "伪造来源"}}).status_code == 400
          and client.get(location).status_code == 404 and counts(factory) == (0, 0, 4))

    truncated = client.post(PATH, json=request, headers={TRUNCATE: "1"})
    try:
        truncated.json()
        received_incomplete_json = False
    except ValueError:
        received_incomplete_json = True
    check("真实 HTTP 响应在提交后截断", truncated.status_code == 201 and received_incomplete_json)
    with httpx.Client(base_url=base, trust_env=False, timeout=10) as second:
        committed = response_json(second.get(location))
        result = committed["result"]
        check("隔离客户端读到已提交部分成功、编辑稿及原文",
              committed["status"] == "partial" and len(result["created"]) == 3
              and [item["client_draft_id"] for item in result["failed"]] == ["draft-3"]
              and result["failed"][0]["reason"] == "数量超出可保存范围，请核对。"
              and committed["raw_text"] == RAW and committed["observations"] == working
              and committed["source"] == {key: value for key, value in preview.items() if key != "raw_text"}
              and counts(factory) == (3, 1, 4))
        check("同令牌同载荷回放原批次，改载荷 409",
              response_json(second.post(PATH, json=request), 201) == result
              and second.post(PATH, json={**request, "observations": working[::-1]}).status_code == 409
              and counts(factory) == (3, 1, 4))

    success = result["created"][0]["observation_id"]
    detail = response_json(client.get(f"/api/observations/{success}"))
    check("成功观测写入编辑后字段，来源快照可追溯",
          detail["raw_note"] == working[0]["raw_note"] and detail["place"] == working[0]["place"]
          and detail["obs_date"] == working[0]["obs_date"] and detail["species_id"] == working[0]["species_id"]
          and detail["session"]["raw_text"] == RAW
          and current_photos(factory)[ids[1]] == (result["session_id"], success))
    check("失败项和未归属照片留待续办", committed["available_media_ids"] == [ids[0], ids[2]]
          and current_photos(factory)[ids[2]] == ("None", "None"))

    continuation = {
        "confirmed": True, "previous_token": token, "client_token": str(uuid4()),
        "observations": [{**working[2], "count": 3, "raw_note": "续办后的备注"}],
    }
    real_finish = SessionRepository.finish

    def fail_final_snapshot(repository, row, status, snapshot):
        if str(row.client_token) == continuation["client_token"]:
            raise RuntimeError("fixture: fail after updating previous confirmation")
        real_finish(repository, row, status, snapshot)

    with patch.object(SessionRepository, "finish", fail_final_snapshot):
        failed = client.post(PATH, json=continuation)
    check("异常回滚新观测、照片、令牌和上一批续办状态",
          failed.status_code == 500 and counts(factory) == (3, 1, 4)
          and client.get(f"{PATH}/{continuation['client_token']}").status_code == 404
          and response_json(client.get(location))["continued_by"] is None
          and current_photos(factory)[ids[2]] == ("None", "None"))

    competitor = {**continuation, "client_token": str(uuid4())}
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda payload: client.post(PATH, json=payload), (continuation, competitor)))
    check("同一失败批次并发续办只有一个新令牌提交",
          sorted(response.status_code for response in responses) == [201, 409])
    (winner, next_result), = [
        (payload, response.json())
        for payload, response in zip((continuation, competitor), responses, strict=True)
        if response.status_code == 201
    ]
    next_token = winner["client_token"]
    next_status = response_json(client.get(f"{PATH}/{next_token}"))
    check("仅失败草稿用新令牌成功写入且初始来源保留",
          next_status["previous_token"] == token and next_status["status"] == "completed"
          and next_status["source"] == committed["source"] and counts(factory) == (4, 2, 4)
          and next_result["failed"] == []
          and [item["client_draft_id"] for item in next_result["created"]] == ["draft-3"]
          and response_json(client.get(location))["continued_by"] == next_token
          and current_photos(factory)[ids[2]][0] == next_result["session_id"])
    check("续办和原确认均可独立重放", response_json(client.post(PATH, json=winner), 201) == next_result
          and response_json(client.post(PATH, json=request), 201) == result
          and counts(factory) == (4, 2, 4))
    with factory() as session:
        observation_ids = {str(row.id) for row in session.scalars(select(ObservationRow))}
    check("原批次和续办批次各观测 UUID 恰写一次",
          observation_ids == {item["observation_id"] for item in result["created"] + next_result["created"]})
    v2_token = str(uuid4())
    old = {
        "text": RAW, "media_ids": [], "observations": [{**working[2], "count": 3, "photo_ids": []}],
        "confirmed": True, "client_token": v2_token,
    }
    v2_result = response_json(client.post("/api/observations", json=old), 201)
    check("v2 快照语义保留，普通令牌无法当作 C4 状态读取",
          response_json(client.post("/api/observations", json=old), 201) == v2_result
          and client.get(f"{PATH}/{v2_token}").status_code == 404
          and client.post("/api/observations", json={**old, "client_token": token}).status_code == 409)


def browser_flow(browser, base, factory, width, check):
    mobile = width == 360
    context = browser.new_context(
        viewport={"width": width, "height": 950}, has_touch=mobile, is_mobile=mobile,
    )
    other = browser.new_context(viewport={"width": width, "height": 950}, has_touch=mobile, is_mobile=mobile)
    try:
        page = context.new_page()
        page.goto(f"{base}/")
        note = page.locator("#observation-note")
        note.fill(RAW)
        page.get_by_label("选择照片").set_input_files([
            {"name": name, "mimeType": "image/jpeg", "buffer": image} for name, image, _ in FILES
        ])
        expect(page.get_by_text("已上传", exact=True)).to_have_count(len(FILES))
        organize = button(page, "整理备忘并核对来源")
        if mobile:
            organize.tap()
        else:
            organize.click()
        cards = page.locator(".draft-card")
        expect(cards).to_have_count(4)
        first = cards.nth(0)
        source_details = first.get_by_text("查看候选来源", exact=True)
        source_details.focus()
        source_details.press("Enter")
        focus(source_details)
        expect(first.locator("q").filter(has_text=ENTRIES[0][1])).to_be_visible()
        expect(first.get_by_text("昨天", exact=True)).to_be_visible()
        expect(first.get_by_text("登戸", exact=True)).to_be_visible()
        expect(first.get_by_text("早8-12", exact=True)).to_be_visible()
        expect(page.get_by_text("识别判定：归属有歧义", exact=True)).to_be_visible()
        expect(page.get_by_text("识别判定：未识别出候选", exact=True)).to_be_visible()

        select_photo = page.locator(".photo-tile").filter(has_text="matched.jpg").get_by_label("照片归属")
        expect(select_photo).to_have_value("draft-3")
        select_photo.select_option("draft-2")
        first.get_by_label("物种").fill("手动编辑物种")
        first.get_by_label("日期").fill("2026-11-20")
        first.get_by_label("地点").fill("编辑地点" + "观鸟步道" * 24)
        first.get_by_label("工作稿备注").fill("独立于原文的工作稿")
        expect(first.locator("q").filter(has_text=ENTRIES[0][1])).to_be_visible()
        expect(first.get_by_text("初始物种候选：灰喜鹊", exact=True)).to_be_visible()
        expect(cards.nth(1).get_by_text("关联照片 · 1", exact=True)).to_be_visible()
        expect(note).to_have_value(RAW)
        confirm = button(page, "确认写入 4 条")
        layout(page, f"C4 {width}px 整理", select_photo, first.get_by_label("地点"), confirm)
        check(f"{width}px T-03 来源、编辑、照片移派和预览零写入", counts(factory) == (0, 0, 4))

        ambiguous = page.locator(".photo-tile").filter(has_text="ambiguous.jpg").get_by_label("照片归属")
        ambiguous.select_option("draft-3")
        with factory() as session:
            occupied = str(session.scalar(select(PhotoRow.id).where(PhotoRow.original_filename == "ambiguous.jpg")))
        # Claim one photo through the legacy path while the first browser has an open preview.
        owner = page.request.post(f"{base}/api/observations", data={
            "text": "fixture owner", "media_ids": [occupied], "confirmed": True,
            "observations": [{
                "client_draft_id": "fixture-owner", "raw_note": "fixture owner",
                "source": "manual", "photo_ids": [],
            }],
        })
        assert owner.status == 201, owner.text()

        confirm_url = f"{base}{PATH}"
        page.route(
            confirm_url, lambda route: route.continue_(headers={**route.request.headers, TRUNCATE: "1"}),
            times=1,
        )
        with page.expect_response(lambda response: response.url == confirm_url) as interrupted:
            confirm.click()
        request = interrupted.value.request.post_data_json
        expect(page.get_by_text("暂未收到写入结果", exact=True)).to_be_visible()
        expect(note).to_be_disabled()
        link_control = page.get_by_role("link", name="本批确认结果链接", exact=True)
        if mobile:
            bounds = link_control.bounding_box()
            assert bounds and bounds["width"] >= 44 and bounds["height"] >= 44
        link = link_control.get_attribute("href")
        assert link and request["client_token"] in link
        second_device = other.new_page()
        second_device.goto(f"{base}{link}")
        expect(second_device.get_by_role("heading", name="部分记录已写入")).to_be_visible()
        expect(second_device.locator("#observation-note")).to_have_value(RAW)
        expect(second_device.get_by_text("查看已提交的工作稿与来源", exact=True)).to_be_visible()
        second_device.get_by_text("查看已提交的工作稿与来源", exact=True).click()
        expect(second_device.get_by_text("独立于原文的工作稿", exact=True)).to_be_visible()
        second_device.get_by_text("查看候选来源", exact=True).first.click()
        expect(second_device.get_by_text(ENTRIES[0][1], exact=True)).to_be_visible()
        replay = second_device.request.post(confirm_url, data=request)
        check(f"{width}px T-04 独立浏览器读取部分成功并重放同一批次",
              replay.status == 201 and len(replay.json()["created"]) == 3 and counts(factory) == (4, 2, 4))

        page.reload()
        retry = button(page, "重试确认写入")
        expect(retry).to_be_enabled()
        with page.expect_response(lambda response: response.url == confirm_url) as replayed:
            retry.click()
        check(f"{width}px T-04 原浏览器刷新后按原快照重试",
              replayed.value.request.post_data_json == request and replayed.value.json() == replay.json()
              and counts(factory) == (4, 2, 4))

        resume = button(second_device, "续办失败项")
        layout(second_device, f"C4 {width}px 部分成功", resume)
        resume.click()
        expect(second_device.locator(".draft-card")).to_have_count(1)
        expect(second_device.get_by_label("物种")).to_have_value(SWALLOW[0])
        second_device.get_by_label("物种").fill("续办物种")
        available = second_device.locator(".photo-tile").filter(has_text="unknown.jpg").get_by_label("照片归属")
        available.select_option("draft-3")
        expect(second_device.locator("#observation-note")).to_be_disabled()
        continuation = button(second_device, "确认写入 1 条")
        layout(second_device, f"C4 {width}px 续办", available, continuation)
        assert counts(factory) == (4, 2, 4)
        with second_device.expect_response(lambda response: response.url == confirm_url) as completed:
            continuation.click()
        sent = completed.value.request.post_data_json
        expect(second_device.get_by_role("heading", name="全部写入完成")).to_be_visible()
        page.reload()
        expect(page.get_by_role("link", name="查看续办结果", exact=True)).to_be_visible()
        check(f"{width}px T-04 仅失败项由明确操作发起新确认",
              sent["previous_token"] == request["client_token"] and sent["client_token"] != request["client_token"]
              and completed.value.status == 201 and counts(factory) == (5, 3, 4))
    finally:
        context.close()
        other.close()


def main():
    t03 = Checks("T-03 API")
    t04 = Checks("T-04 API")
    browser_checks = Checks("C4 三档 Chromium")
    forbidden = AssertionError("Real providers are forbidden")
    with (
        patch("vibirding.api.app.DeepSeekClient", return_value=FixedMemoModel()),
        patch.object(QuickMemoParser, "reference_date", return_value=date.fromisoformat(REFERENCE)),
        patch("vibirding.llm.deepseek_client.OpenAI", side_effect=forbidden) as deepseek,
        patch.object(BirdIdTool, "identify", side_effect=forbidden) as real_recognition,
        patch.object(EbirdTaxonomyAdapter, "fetch_entries", side_effect=forbidden) as ebird,
        patch("vibirding.api.app.BirdIdTool") as recognition,
        TemporaryDirectory(prefix="vibirding-c4-") as tmp,
    ):
        recognition.return_value.identify.side_effect = identify
        directory = Path(tmp)
        with temporary_schema("v3_c4_api") as factory:
            names = seed(factory)
            app = truncate_committed_response(create_app(session_factory=factory, media_dir=directory / "api"))
            with serve(app, directory / "vite-api.log") as base:
                with httpx.Client(base_url=base, trust_env=False, timeout=10) as client:
                    preview, working, ids = api_review(client, factory, names, t03)
                    api_confirmation(base, client, factory, preview, working, ids, t04)
        t03.report()
        t04.report()

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            for width in (1024, 736, 360):
                with temporary_schema("v3_c4_browser") as factory:
                    seed(factory)
                    app = truncate_committed_response(create_app(
                        session_factory=factory, media_dir=directory / str(width),
                    ))
                    with serve(app, directory / f"vite-{width}.log") as base:
                        browser_flow(browser, base, factory, width, browser_checks)
            browser.close()
        browser_checks.report()
        deepseek.assert_not_called()
        real_recognition.assert_not_called()
        ebird.assert_not_called()
        print("真实 provider 调用 0", flush=True)


if __name__ == "__main__":
    main()
