#!/usr/bin/env python
"""D2 acceptance through real HTTP, isolated PostgreSQL and Chromium."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy.orm import Session

from scripts.check_v2_frontend_acceptance import BROWSER_WIDTHS, jpeg, layout, serve
from scripts.check_v3_c4_memo_review import Checks
from scripts.check_v3_c5_outings import payload
from scripts.check_v3_d1_dialogue_query import ANCHOR, PATH, ask, database_content
from scripts.db_test_support import temporary_schema
from vibirding.api.app import create_app
from vibirding.db.models import DialogueWriteAuditRow, ObservationRow, OutingMemoRow, PhotoRow, SessionRow
from vibirding.db.repository import SpeciesRepository
from vibirding.schemas import ModelResponse, SpeciesCatalogEntry
from vibirding.services.dialogue_query import DialogueQueryService
from vibirding.tools import locations

RECORDS = "/api/observations"
OUTINGS = "/api/outings"
ADD = "新增昨天在杉湾小径看到的2只白鹭，正在觅食"
UPDATE = "把刚才的家燕改成4只"
DELETE = "删除在杉湾小径看到的白鹭观测"
DELETE_PHOTO_RECORD = "删除2026-10-11在荒川的家燕观测"
DELETE_MISSING = "删除2020-01-01的家燕观测"
CHANGE_DATE = "把2026-10-11的家燕日期改成今天"
ADD_OUTING = "新增经历「秋日漫步」，地点是杉湾小径"
UPDATE_OUTING = "把经历「秋日漫步」改名为「湿地漫步」"
DELETE_OUTING = "删除经历「湿地漫步」"
CHOOSE_PLACE_AND_SPECIES = "新增河口的燕子"
INVALID = "把家燕改成不确定的数量"
PARTIAL = "新增家燕，日期是期末考结束那天"
FORGED = "新增家燕"
BULK = "批量删除今天所有家燕"
PRIVATE = "MODEL_PRIVATE_SENTINEL"
TODAY = {"kind": "today"}
CATALOG = {
    "white": ("白鹭", "Egretta garzetta", []),
    "swallow": ("家燕", "Hirundo rustica", ["燕子"]),
    "other": ("金腰燕", "Cecropis daurica", ["燕子"]),
}
INTENTS = {
    ADD: {"kind": "create_observation", "changes": {
        "species": "白鹭", "obs_date": "yesterday", "place": "杉湾小径", "count": 2, "behavior": "觅食",
    }},
    UPDATE: {"kind": "update_observation", "target": {"species": "家燕", "time": TODAY}, "changes": {"count": 4}},
    DELETE: {"kind": "delete_observation", "target": {"place": "杉湾小径", "species": "白鹭"}},
    DELETE_PHOTO_RECORD: {"kind": "delete_observation", "target": {
        "species": "家燕", "place": "荒川", "time": {
            "kind": "absolute", "date_from": "2026-10-11", "date_to": "2026-10-11",
        },
    }},
    DELETE_MISSING: {"kind": "delete_observation", "target": {
        "species": "家燕", "time": {"kind": "absolute", "date_from": "2020-01-01", "date_to": "2020-01-01"},
    }},
    CHANGE_DATE: {"kind": "update_observation", "target": {
        "species": "家燕", "time": {"kind": "absolute", "date_from": "2026-10-11", "date_to": "2026-10-11"},
    }, "changes": {"obs_date": "today"}},
    ADD_OUTING: {"kind": "create_outing", "changes": {"title": "秋日漫步", "place": "杉湾小径"}},
    UPDATE_OUTING: {"kind": "update_outing", "target": {"outing": {"kind": "named", "title": "秋日漫步"}},
                    "changes": {"title": "湿地漫步"}},
    DELETE_OUTING: {"kind": "delete_outing", "target": {"outing": {"kind": "named", "title": "湿地漫步"}}},
    CHOOSE_PLACE_AND_SPECIES: {"kind": "create_observation", "changes": {"species": "燕子", "place": "河口"}},
    INVALID: {"kind": "update_observation", "target": {"species": "家燕"}, "changes": {"count": PRIVATE}},
    PARTIAL: {"kind": "clarify", "fields": ["obs_date"]},
    FORGED: {"kind": "create_observation", "changes": {"species": "白鹭"}},
    BULK: {"kind": "unsupported"},
}


class FixedModel:
    def __init__(self):
        self.calls = Counter()

    def complete(self, messages, tools=None):
        assert tools is None
        assert [message["role"] for message in messages] == ["system", "user"]
        question = messages[-1]["content"]
        self.calls[question] += 1
        return ModelResponse(text=json.dumps(INTENTS[question], ensure_ascii=False), stop_reason="end_turn")


def seed(factory, media):
    fixture = {name: uuid4() for name in ("first", "second", "photo_record", "photo", "batch")}
    now = datetime(2026, 11, 29, 1, tzinfo=timezone.utc)
    photo = jpeg("red")
    fingerprint = sha256(photo).hexdigest()
    media.mkdir()
    (media / f"{fingerprint}.jpg").write_bytes(photo)
    fixture["image"] = photo
    with factory.begin() as db:
        entries = SpeciesRepository(db).upsert_many([
            SpeciesCatalogEntry(canonical_chinese_name=label, scientific_name=scientific, aliases=aliases,
                                taxonomy_source="fixture", taxonomy_key=key)
            for key, (label, scientific, aliases) in CATALOG.items()
        ])
        fixture["catalog"] = {entry.taxonomy_key: entry.id for entry in entries}
        db.add(SessionRow(id=fixture["batch"], created_at=now, raw_text="原始批次", status="completed"))
        db.flush()
        for name, day, count, note in (
            ("first", ANCHOR.isoformat(), 1, "河畔第一条"),
            ("second", ANCHOR.isoformat(), 2, "河畔第二条"),
            ("photo_record", "2026-10-11", 3, "带照片的旧观测"),
        ):
            db.add(ObservationRow(
                id=fixture[name], timestamp=now, species="家燕", species_id=fixture["catalog"]["swallow"],
                identity_status="confirmed", source="text", obs_date=day, place="荒川", count=count, raw_note=note,
                session_id=fixture["batch"] if name == "photo_record" else None,
            ))
        db.flush()
        db.add(PhotoRow(
            id=fixture["photo"], content_hash=fingerprint, storage_path=f"{fingerprint}.jpg",
            original_filename="旧原件.jpg", mime_type="image/jpeg", size_bytes=len(photo),
            session_id=fixture["batch"], observation_id=fixture["photo_record"],
        ))
    return fixture


def choose(client, step, value, status=200):
    return payload(client.post(PATH, json={"selection_token": step["selection_token"], "value": str(value)}), status)


def confirm(client, step, status=200):
    return payload(client.post(f"{PATH}/confirm", json={"preview_token": step["preview_token"], "confirmed": True}), status)


def cancel(client, step, status=200):
    return payload(client.post(f"{PATH}/cancel", json={"preview_token": step["preview_token"]}), status)


def get_record(client, observation_id):
    return payload(client.get(f"{RECORDS}/{observation_id}"))


def check_audit(factory, step, outcome):
    with factory() as db:
        audit = db.get(DialogueWriteAuditRow, UUID(step["preview_token"]))
        return (audit.intent, str(audit.target_id), audit.summary, audit.executed_at) == (
            step["kind"], outcome["target_id"], {key: step[key] for key in ("before", "after", "summary")},
            datetime.fromisoformat(outcome["executed_at"]),
        )


def check_api(client, factory, model, fixture, media, checks):
    before = database_content(factory)
    preview = ask(client, ADD)
    checks("新增预览展示日期、物种、原文等确切字段，所有表无变化", (
        preview["kind"] == "create_observation" and preview["target_id"] is None
        and preview["after"]["species_label"] == "白鹭" and preview["after"]["raw_note"] == ADD
        and preview["after"]["obs_date"] == "2026-11-28" and preview["after"]["place"] == "杉湾小径"
        and preview["after"]["behavior"] == "觅食" and preview["after"]["count"] == 2
        and database_content(factory) == before
    ))
    checks("无确认、非严格 true、附加载荷及伪造令牌均不能写", (
        all(client.post(f"{PATH}/confirm", json={"preview_token": preview["preview_token"], **extra}).status_code == 422
            for extra in ({}, {"confirmed": False}, {"confirmed": "true"}, {"confirmed": 1},
                          {"confirmed": True, "changes": {"count": 99}}))
        and client.post(f"{PATH}/confirm", json={"preview_token": str(uuid4()), "confirmed": True}).status_code == 409
        and database_content(factory) == before
    ))
    with ThreadPoolExecutor(max_workers=2) as pool:
        created, replay = list(pool.map(lambda _: confirm(client, preview), range(2)))
    stored = get_record(client, created["target_id"])
    checks("并发确认只新增一条观测及一条审计，重放返回原结果", (
        created == replay and stored["species_label"] == "白鹭" and stored["raw_note"] == ADD
        and len(database_content(factory)["observations"]) == len(before["observations"]) + 1
        and len(database_content(factory)["dialogue_write_audit"]) == 1
        and check_audit(factory, preview, created)
        and "已确认" in cancel(client, preview, 409)["detail"]
    ))

    before = database_content(factory)
    step = ask(client, UPDATE)
    checks("T-12 同种同日多候选，拒绝候选之外的 UUID，点选前无写入", (
        step["status"] == "write_clarification" and step["slot"] == "observation_id"
        and {item["value"] for item in step["candidates"]} == {str(fixture["first"]), str(fixture["second"])}
        and choose(client, step, fixture["photo_record"], 400)["category"] == "web"
        and database_content(factory) == before
    ))
    step = choose(client, step, fixture["first"])
    checks("T-12 显示定向前后值，取消后令牌失效，全部业务与审计保持原值", (
        step["target_id"] == str(fixture["first"]) and step["before"] == {"count": 1} and step["after"] == {"count": 4}
        and database_content(factory) == before and cancel(client, step) == {"status": "cancelled"}
        and "取消" in confirm(client, step, 409)["detail"] and database_content(factory) == before
    ))
    step = choose(client, ask(client, UPDATE), fixture["second"])
    updated = confirm(client, step)
    checks("T-12 确认只更新指定观测，审计含前后值，点选及确认无模型调用", (
        get_record(client, fixture["first"])["count"] == 1 and get_record(client, fixture["second"])["count"] == 4
        and check_audit(factory, step, updated) and model.calls[UPDATE] == 2
    ))
    stale = choose(client, ask(client, UPDATE), fixture["first"])
    payload(client.patch(f"{RECORDS}/{fixture['first']}", json={"count": 3, "version": 1}))
    before = database_content(factory)
    checks("T-12 通过既有管理入口修改导致旧预览冲突，审计和记录无追加变更", (
        "重新" in confirm(client, stale, 409)["detail"] and database_content(factory) == before
    ))
    payload(client.patch(f"{RECORDS}/{fixture['second']}", json={"count": 2, "version": 2}))

    before = database_content(factory)
    change = ask(client, CHANGE_DATE)
    checks("修改日期预览为具体 ISO 日期，可取消", (
        change["before"] == {"obs_date": "2026-10-11"} and change["after"] == {"obs_date": "2026-11-29"}
        and cancel(client, change) == {"status": "cancelled"} and database_content(factory) == before
    ))
    step = ask(client, DELETE_PHOTO_RECORD)
    checks("删除预览只摘要这条观测及关联照片，不提前改库", (
        step["target_id"] == str(fixture["photo_record"]) and step["summary"]["photo_count"] == 1
        and step["summary"]["raw_note"] == "带照片的旧观测" and database_content(factory) == before
    ))
    deleted = confirm(client, step)
    with factory() as db:
        photo = db.get(PhotoRow, fixture["photo"])
        retained = photo.observation_id is None and photo.session_id == fixture["batch"]
        retained = retained and (media / photo.storage_path).read_bytes() == fixture["image"]
    checks("删除只移除指定观测，批次和原件可用，审计仍可读取", (
        retained and client.get(f"{RECORDS}/{fixture['photo_record']}").status_code == 404
        and check_audit(factory, step, deleted)
    ))
    vanished = ask(client, DELETE)
    assert client.delete(f"{RECORDS}/{stored['observation_id']}").status_code == 204
    before = database_content(factory)
    checks("不存在的目标在解释或确认阶段明确返回 404，无副作用", (
        "找不到" in ask(client, DELETE_MISSING, 404)["detail"]
        and "找不到" in confirm(client, vanished, 404)["detail"] and database_content(factory) == before
    ))

    step = ask(client, ADD_OUTING)
    created_outing = confirm(client, step)
    outing_id = created_outing["target_id"]
    checks("新增经历通过 C5 创建并留审计", (
        step["after"]["title"] == "秋日漫步" and step["after"]["place"] == "杉湾小径"
        and payload(client.get(f"{OUTINGS}/{outing_id}"))["title"] == "秋日漫步"
        and check_audit(factory, step, created_outing)
    ))
    step = ask(client, UPDATE_OUTING)
    changed_outing = confirm(client, step)
    checks("经历改名显示前后值并确认到同一 ID", (
        step["before"] == {"title": "秋日漫步"} and step["after"] == {"title": "湿地漫步"}
        and changed_outing["target_id"] == outing_id and check_audit(factory, step, changed_outing)
    ))
    stale_outing = ask(client, DELETE_OUTING)
    with factory.begin() as db:
        memo_session = db.get(SessionRow, fixture["batch"])
        db.add(OutingMemoRow(id=memo_session.id, outing_id=UUID(outing_id)))
        db.flush()
        memo_session.outing_memo_id = memo_session.id
    before = database_content(factory)
    checks("经历在预览后增加批次时拒绝旧删除", (
        confirm(client, stale_outing, 409)["category"] == "web" and database_content(factory) == before
    ))
    step = ask(client, DELETE_OUTING)
    removed_outing = confirm(client, step)
    with factory() as db:
        batch = db.get(SessionRow, fixture["batch"])
        retained = batch.raw_text == "原始批次" and batch.outing_memo_id is None
        retained = retained and db.get(PhotoRow, fixture["photo"]).session_id == batch.id
    checks("删除含备忘的经历解除分组，保留原文、批次及原件", (
        retained and step["summary"]["batch_count"] == step["summary"]["memo_count"] == 1
        and client.get(f"{OUTINGS}/{outing_id}").status_code == 404 and check_audit(factory, step, removed_outing)
    ))

    before = database_content(factory)
    step = ask(client, CHOOSE_PLACE_AND_SPECIES)
    next_step = choose(client, step, "多摩川")
    ready = choose(client, next_step, fixture["catalog"]["swallow"])
    checks("写入地点及物种歧义逐槽点选，零额外模型调用且预览可取消", (
        step["slot"] == "change_place" and next_step["slot"] == "change_species_id"
        and ready["after"]["place"] == "多摩川" and ready["after"]["species_label"] == "家燕"
        and cancel(client, ready)["status"] == "cancelled" and model.calls[CHOOSE_PLACE_AND_SPECIES] == 1
        and database_content(factory) == before
    ))
    rejected = ask(client, INVALID, 502)
    checks("错类型指明字段且不泄露模型内容，部分无解、名称伪造及批量拒绝", (
        "数量" in rejected["detail"] and PRIVATE not in str(rejected)
        and "日期" in ask(client, PARTIAL, 400)["detail"]
        and "物种" in ask(client, FORGED, 400)["detail"] and ask(client, BULK, 400)["category"] == "web"
        and database_content(factory) == before
    ))

    step = ask(client, ADD)
    original_add = Session.add

    def fail_audit(session, instance, *args, **kwargs):
        if isinstance(instance, DialogueWriteAuditRow):
            raise RuntimeError("fixture audit failure")
        return original_add(session, instance, *args, **kwargs)

    with patch("sqlalchemy.orm.Session.add", fail_audit):
        failed = confirm(client, step, 500)
    checks("审计写入失败回滚整个业务写入，原预览仍可取消", (
        failed["category"] == "web" and database_content(factory) == before
        and cancel(client, step)["status"] == "cancelled"
    ))


def check_browser(browser, base, width, fixture, client, checks):
    with browser.new_context(viewport={"width": width, "height": 900}, has_touch=width <= 560) as context:
        page = context.new_page()
        page.goto(f"{base}/dialogue-query")
        textbox = page.get_by_role("textbox", name="想查询或修改什么？")

        def submit(question):
            textbox.fill(question)
            page.get_by_role("button", name="发送", exact=True).click()

        def preview(operation):
            region = page.get_by_role("region", name=f"变更预览 · {operation}")
            expect(region).to_be_visible()
            return region

        submit(ADD)
        region = preview("新增观测")
        expect(region).to_contain_text("杉湾小径")
        expect(region).to_contain_text("2026-11-28")
        add_button = region.get_by_role("button", name="确认新增")
        layout(page, "D2 create preview", textbox, region, add_button)
        assert not payload(client.get(f"{RECORDS}?place=杉湾小径"))["items"]
        if width <= 560:
            add_button.tap()
        else:
            add_button.press("Enter")
        expect(page.get_by_text("已新增观测。", exact=True)).to_be_visible()
        checks(f"{width}px 新增先看预览再显式确认", True)

        submit(UPDATE)
        chooser = page.get_by_role("region", name="请选择要修改或删除的观测")
        second = chooser.get_by_role("button", name="河畔第二条", exact=False)
        expect(second).to_be_visible()
        layout(page, "D2 select record", second)
        second.click()
        region = preview("修改观测")
        expect(region).to_contain_text("原值 2 → 新值 4")
        assert get_record(client, fixture["second"])["count"] == 2
        region.get_by_role("button", name="取消").click()
        expect(page.get_by_text("已取消，未保存变更。", exact=True)).to_be_visible()
        assert get_record(client, fixture["second"])["count"] == 2
        checks(f"{width}px 歧义可点选、前后值可见、取消无写入", True)

        submit(UPDATE)
        second.click()
        preview("修改观测").get_by_role("button", name="确认修改").click()
        expect(page.get_by_text("已修改观测。", exact=True)).to_be_visible()
        assert get_record(client, fixture["second"])["count"] == 4
        checks(f"{width}px 确认仅修改目标观测", True)

        submit(DELETE)
        region = preview("删除观测")
        expect(region).to_contain_text("白鹭")
        expect(region).to_contain_text("删除这一条观测")
        assert len(payload(client.get(f"{RECORDS}?place=杉湾小径"))["items"]) == 1
        region.get_by_role("button", name="确认删除").click()
        expect(page.get_by_text("已删除观测。", exact=True)).to_be_visible()
        assert not payload(client.get(f"{RECORDS}?place=杉湾小径"))["items"]
        checks(f"{width}px 删除单条且明确确认", True)

        submit(INVALID)
        expect(page.get_by_role("alert")).to_contain_text("数量")
        expect(page.get_by_role("button", name="确认修改")).to_have_count(0)
        expect(textbox).to_have_value(INVALID)
        checks(f"{width}px 非法字段有反馈且无法确认", True)

        current = get_record(client, fixture["second"])
        payload(client.patch(f"{RECORDS}/{fixture['second']}", json={"count": 2, "version": current["version"]}))


def main():
    api, browser_checks = Checks("D2 API"), Checks("D2 Chromium")
    model = FixedModel()
    with (
        patch("vibirding.api.app.DeepSeekClient", return_value=model),
        patch("vibirding.llm.deepseek_client.OpenAI", side_effect=AssertionError("Real providers are forbidden")),
        patch.object(DialogueQueryService, "reference_date", return_value=ANCHOR),
        patch.dict(locations.DIALOGUE_PLACE_ALIASES, {"河口": ("多摩川", "荒川")}),
        TemporaryDirectory(prefix="vibirding-d2-") as directory,
        temporary_schema("v3_d2_dialogue_write") as factory,
    ):
        root = Path(directory)
        media = root / "media"
        fixture = seed(factory, media)
        app = create_app(session_factory=factory, media_dir=media)
        with serve(app, root / "vite.log") as base, httpx.Client(base_url=base, timeout=10, trust_env=False) as client:
            check_api(client, factory, model, fixture, media, api)
            api.report()
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                try:
                    for width in BROWSER_WIDTHS:
                        check_browser(browser, base, width, fixture, client, browser_checks)
                finally:
                    browser.close()
    browser_checks.report()


if __name__ == "__main__":
    main()
