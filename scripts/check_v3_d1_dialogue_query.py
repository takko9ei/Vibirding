#!/usr/bin/env python
"""D1 acceptance with fixed intents, isolated PostgreSQL and real Chromium."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import event, select

from scripts.check_v2_frontend_acceptance import BROWSER_WIDTHS, layout, serve
from scripts.check_v3_c4_memo_review import Checks
from scripts.check_v3_c5_outings import payload
from scripts.db_test_support import temporary_schema
from vibirding.api.app import create_app
from vibirding.db.models import Base, ObservationRow, OutingMemoRow, OutingRow, SessionRow
from vibirding.llm.deepseek_client import DeepSeekClient
from vibirding.schemas import ModelResponse, SpeciesCatalogEntry, ToolCall
from vibirding.services.dialogue_query import DialogueQueryService
from vibirding.services.taxonomy import TaxonomyService
from vibirding.tools import locations

PATH = "/api/dialogue-query"
ANCHOR = date(2026, 11, 29)
NOW = datetime(2026, 11, 29, tzinfo=timezone.utc)
LATEST = "上次去河口看到了哪些鸟？"
REGION = "去年秋天在东京看到了哪些鸟？"
SWALLOW = "我在哪里见过家燕？"
AMBIGUOUS = "我在哪里见过燕子？"
GROUP_COUNT = "我一共记录过几种鸻鹬类？"
RAPTORS = "上个月在多摩川看到的猛禽有哪些？"
MANY = "长列表一共有几条记录？"
RETRY = "上个月有哪些记录？"
WRITE = "删掉那条"
EMPTY = "何时看到过雪鸮？"
FORGED_UUID = "f0000000-0000-4000-8000-000000000001"
FIXED = {
    LATEST: {"kind": "list_observations", "place": "河口", "outing": {"kind": "latest"}},
    REGION: {"kind": "list_observations", "place": "东京", "time": {"kind": "last_autumn"}},
    SWALLOW: {"kind": "list_observations", "species": "家燕"},
    AMBIGUOUS: {"kind": "list_observations", "species": "燕子"},
    GROUP_COUNT: {"kind": "count_species", "group": "shorebirds"},
    RAPTORS: {"kind": "list_observations", "place": "多摩川", "group": "raptors", "time": {"kind": "last_month"}},
    MANY: {"kind": "count_observations", "place": "长列表"},
    RETRY: {"kind": "list_observations", "time": {"kind": "last_month"}},
    WRITE: {"kind": "write"},
    EMPTY: {"kind": "list_observations", "species": "雪鸮"},
    "天气怎么样？": {"kind": "unsupported"},
    "就那个": {"kind": "clarify"},
    "银河公园看过什么？": {"kind": "list_observations", "place": "银河公园"},
    "哪里看过？": {"kind": "list_observations", "place": "多摩川"},
    "未知物种在哪里？": {"kind": "list_observations", "species": "未知物种"},
    "坏 JSON": "MODEL_PRIVATE_SENTINEL[",
    "重复键": '{"kind":"write","kind":"list_observations"}',
    "代码围栏": '```json\n{"kind":"list_observations"}\n```',
    "伪造物种 ID": {"kind": "list_observations", "species_id": FORGED_UUID},
    "UUID 当名称": {"kind": "list_observations", "species": FORGED_UUID},
    "模型生成 SQL": {"kind": "list_observations", "sql": "MODEL_PRIVATE_SENTINEL"},
    "未知意图": {"kind": "delete_observation"},
    "错类型": {"kind": "list_observations", "place": 7},
    "长名称": {"kind": "list_observations", "place": "X" * 201},
    "未知类群": {"kind": "list_observations", "group": "waterbirds"},
    "错误日期": {"kind": "list_observations", "time": {"kind": "absolute", "date_from": "2025-02-30", "date_to": "2025-03-01"}},
    "反向日期": {"kind": "list_observations", "time": {"kind": "absolute", "date_from": "2025-09-02", "date_to": "2025-09-01"}},
    "禁止相对日期携带起点": {"kind": "list_observations", "time": {"kind": "today", "date_from": "2025-09-02"}},
    "截断 JSON": {"kind": "list_observations"},
    "同时查家燕和猛禽": {"kind": "list_observations", "species": "家燕", "group": "raptors"},
    "补录前的经历里有什么？": {"kind": "list_observations", "outing": {"kind": "named", "title": "补录前的经历"}},
    "无日期经历里有什么？": {"kind": "list_observations", "outing": {"kind": "named", "title": "无日期经历"}},
    "海边栈道看过什么？": {"kind": "list_observations", "place": "海边栈道"},
}


class FixedModel:
    def __init__(self):
        self.calls = Counter()

    def complete(self, messages, tools=None):
        assert tools is None
        assert [row["role"] for row in messages] == ["system", "user"]
        question = messages[-1]["content"]
        self.calls[question] += 1
        if question == RETRY and self.calls[question] % 2:
            raise TimeoutError("MODEL_PRIVATE_SENTINEL")
        if question == "试图调用工具":
            return ModelResponse(
                stop_reason="tool_use",
                tool_calls=[ToolCall(id="fixture", name="delete_observation")],
            )
        response = FIXED[question]
        return ModelResponse(
            stop_reason="max_tokens" if question == "截断 JSON" else "end_turn",
            text=response if isinstance(response, str) else json.dumps(response, ensure_ascii=False),
        )


def seed(factory):
    species = TaxonomyService(factory).import_entries([
        SpeciesCatalogEntry(
            taxonomy_source="ebird", taxonomy_key=key, canonical_chinese_name=name, scientific_name=scientific,
            aliases=aliases,
        )
        for key, name, scientific, aliases in (
            ("barswa", "家燕", "Hirundo rustica", ["燕子"]),
            ("y00621", "燕子", "Cecropis daurica", ["金腰燕"]),
            ("lirplo", "金眶鸻", "Thinornis dubius", ["金眶鸻旧名"]),
            ("comsan", "矶鹬", "Actitis hypoleucos", []),
            ("perfal", "游隼", "Falco peregrinus", []),
            ("litegr", "白鹭", "Egretta garzetta", []),
            ("snoowl1", "雪鸮", "Bubo scandiacus", []),
        )
    ])
    ids = {row.taxonomy_key: row.id for row in species}
    with factory.begin() as db:
        def outing(title, place, day):
            item = OutingRow(id=uuid4(), title=title, place=place, obs_date=day, created_at=NOW)
            db.add(item)
            db.flush()
            batch = SessionRow(id=uuid4(), created_at=NOW, raw_text="出行备忘", status="completed")
            db.add(batch)
            db.flush()
            db.add(OutingMemoRow(id=batch.id, outing_id=item.id))
            db.flush()
            batch.outing_memo_id = batch.id
            return item.id, batch.id

        old_outing, old = outing("补录前的经历", "多摩川", date(2026, 10, 3))
        main_outing, main = outing("多摩川早场", "多摩川", date(2026, 10, 6))
        other_outing, other = outing("多摩川晚场", "Tama River", date(2026, 10, 6))
        _, different_place = outing("荒川出行", "荒川", date(2026, 11, 6))
        outing("无日期经历", "多摩川", None)
        outing("预定未来", "多摩川", date(2026, 12, 1))
        outing("尚未记录鸟种的经历", "海边栈道", date(2026, 10, 1))

        def obs(key, label, place, day, *, batch=None, identity="confirmed"):
            row = ObservationRow(
                id=uuid4(), timestamp=NOW, species_id=ids.get(key), species=label, place=place,
                obs_date=day, session_id=batch, identity_status=identity, raw_note=f"原文：{label}", source="user",
            )
            db.add(row)
            return row.id

        main_record = obs("perfal", "游隼", "多摩川", "2026-10-06", batch=main)
        other_record = obs("litegr", "白鹭", "Tama River", "2026-10-06", batch=other)
        old_record = obs("litegr", "白鹭（后补录）", "多摩川", "2026-10-03", batch=old)
        obs("litegr", "白鹭", "荒川", "2026-11-06", batch=different_place)
        first = obs("barswa", "家燕", "葛西临海公园", "2025-09-01")
        last = obs("barswa", "家燕", "東京都", "2025-11-30")
        obs("litegr", "白鹭", "东京", "2025-12-01")
        obs("litegr", "白鹭", "东京湾外", "2025-10-01")
        obs("litegr", "白鹭", "东京", None)
        obs("litegr", "白鹭", "东京", "2025-09-31")
        third = obs("barswa", "燕子（旧标签）", "荒川", "2025-10-11")
        confusing = obs("y00621", "家燕", "荒川", "2025-11-12")
        obs(None, "家燕", "荒川", "2025-11-13", identity="unmapped")
        obs("barswa", "家燕", "荒川", "2025-11-14", identity="pending_review")
        waders = [
            obs("lirplo", label, "多摩川", day)
            for label, day in (("金眶鸻", "2025-12-12"), ("金眶鸻旧名", "2025-07-01"), ("小鸻", None))
        ]
        waders.append(obs("comsan", "矶鹬", "多摩川", "2025-10-03"))
        obs("perfal", "游隼待复核", "多摩川", "2026-10-11", identity="pending_review")
        obs("perfal", "游隼（歧义地名）", "河口", "2026-10-12")
        many = {obs(None, "长记录", "长列表", None, identity="unmapped") for _ in range(23)}
    return {
        "species": ids, "main": main_outing, "other": other_outing, "old": old_outing,
        "main_record": main_record, "other_record": other_record, "old_record": old_record,
        "region_records": {first, last}, "swallow_records": {first, last, third}, "confusing": confusing,
        "waders": set(waders), "many": many,
    }


def ask(client, question, status=200):
    return payload(client.post(PATH, json={"question": question}), status)


def follow(client, response, selected=None, cursor=None, status=200):
    continuation = response["continuation"]
    if selected is not None:
        continuation = {
            **continuation,
            "selections": {**continuation["selections"], response["slot"]: str(selected)},
        }
    return payload(client.post(PATH, json={"continuation": continuation, "cursor": cursor}), status)


def ids(response):
    return {item["observation_id"] for item in response["observations"]["items"]}


def as_strings(values):
    return {str(value) for value in values}


def database_content(factory):
    with factory() as db:
        return {
            name: list(db.execute(select(table).order_by(*table.primary_key.columns)).all())
            for name, table in Base.metadata.tables.items()
        }


def check_api(client, factory, model, fixture):
    t09, t10, t11 = Checks("T-09 API"), Checks("T-10 API"), Checks("T-11 API")
    t15, boundary = Checks("D1 T-15 计种"), Checks("D1 白名单与只读")

    start = ask(client, LATEST)
    t09("同名地点先澄清，不能提前返回明细",
        start["status"] == "clarification" and start["slot"] == "place"
        and {item["label"] for item in start["candidates"]} == {"多摩川", "荒川"}
        and "observations" not in start)
    next_step = follow(client, start, "多摩川")
    t09("最大真实出行日期同日两趟均可选，排除旧趟、无日期及未来经历",
        next_step["slot"] == "outing_id"
        and {item["value"] for item in next_step["candidates"]} == as_strings({fixture["main"], fixture["other"]})
        and all("2026-10-06" in item["detail"] for item in next_step["candidates"]))
    result = follow(client, next_step, fixture["main"])
    t09("只取所选经历显式成员，续查零模型调用",
        result["conditions"]["outing"]["outing_id"] == str(fixture["main"])
        and result["conditions"]["place"] == "多摩川"
        and ids(result) == {str(fixture["main_record"])}
        and model.calls[LATEST] == 1)
    t09("伪造选项和晚录入的旧经历均不能越过候选范围",
        follow(client, start, "东京", status=400)["category"] == "web"
        and follow(client, next_step, fixture["old"], status=400)["category"] == "web")
    t09("可按具名经历查看后补录项目，也可打开无日期经历",
        ids(ask(client, "补录前的经历里有什么？")) == {str(fixture["old_record"])}
        and ids(ask(client, "无日期经历里有什么？")) == set())

    region = ask(client, REGION)
    echo = region["conditions"]
    t10("按东京时区回显参考日、前一年的秋季两端和地区口径",
        (echo["reference_date"], echo["timezone"], echo["date_from"], echo["date_to"], echo["place"], echo["place_kind"])
        == ("2026-11-29", "Asia/Tokyo", "2025-09-01", "2025-11-30", "东京", "region"))
    t10("首末两日、子地点、地区别名命中；地区外、无日期、坏日期和区间外均排除",
        ids(region) == as_strings(fixture["region_records"]))
    raptors = ask(client, RAPTORS)
    t10("上个月按月历解释，猛禽由白名单匹配并排除待复核和歧义地点",
        raptors["conditions"]["date_from"] == "2026-10-01"
        and raptors["conditions"]["date_to"] == "2026-10-31"
        and raptors["conditions"]["group_label"] == "猛禽（eBird v2026）"
        and ids(raptors) == {str(fixture["main_record"])})
    outing_place = ask(client, "海边栈道看过什么？")
    t10("仅在经历中保存的地点可解释，按观测查阅时返回空结果",
        outing_place["conditions"]["place"] == "海边栈道"
        and outing_place["conditions"]["outing"] is None and ids(outing_place) == set())

    swallow = ask(client, SWALLOW)
    t11("家燕使用真实规范 ID，返回所见地点和日期，排除自由标签、待复核及易混种",
        ids(swallow) == as_strings(fixture["swallow_records"])
        and {row["species_id"] for row in swallow["observations"]["items"]} == {str(fixture["species"]["barswa"])}
        and {(row["place"], row["obs_date"]) for row in swallow["observations"]["items"]}
        == {("葛西临海公园", "2025-09-01"), ("東京都", "2025-11-30"), ("荒川", "2025-10-11")})
    ambiguity = ask(client, AMBIGUOUS)
    t11("同名跨规范名和别名时列出所有候选，且只能选择候选中的 UUID",
        ambiguity["slot"] == "species_id"
        and {item["value"] for item in ambiguity["candidates"]}
        == as_strings({fixture["species"]["barswa"], fixture["species"]["y00621"]})
        and follow(client, ambiguity, fixture["species"]["perfal"], status=400)["category"] == "web"
        and ids(follow(client, ambiguity, fixture["species"]["y00621"])) == {str(fixture["confusing"])}
        and model.calls[AMBIGUOUS] == 1)
    t11("名录有物种但无确认观测时返回带条件的空结果",
        ids(ask(client, EMPTY)) == set() and swallow["conditions"]["species"] == "家燕")
    t11("拒绝伪造的未知地、未出现在问题中的已知地，以及未知物种",
        all(ask(client, question, 400)["category"] == "web"
            for question in ("银河公园看过什么？", "哪里看过？", "未知物种在哪里？")))

    groups = ask(client, GROUP_COUNT)
    t15("三种展示标签归并为一个 ID，另一物种独立计数，缺日期已确认记录仍可钻取",
        groups["total"] == 2 and ids(groups) == as_strings(fixture["waders"])
        and groups["conditions"]["group_label"] == "鸻鹬类（eBird v2026）")
    first_page = ask(client, MANY)
    cursor = first_page["observations"]["next_cursor"]
    second_page = follow(client, first_page, cursor=cursor)
    t15("聚合对全量而非当前页计数，游标完整遍历且翻页零模型调用",
        first_page["total"] == second_page["total"] == 23
        and len(ids(first_page)) == 20 and len(ids(second_page)) == 3
        and ids(first_page).isdisjoint(ids(second_page))
        and ids(first_page) | ids(second_page) == as_strings(fixture["many"])
        and not second_page["observations"]["has_more"] and model.calls[MANY] == 1)
    t15("游标绑定已解释条件，伪造或跨条件复用被拒绝",
        follow(client, first_page, cursor="invalid", status=400)["category"] == "web"
        and follow(client, groups, cursor=cursor, status=400)["category"] == "web")

    statements = []

    def capture_sql(_connection, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    engine = factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", capture_sql)
    try:
        for question in (
            "坏 JSON", "重复键", "代码围栏", "伪造物种 ID", "UUID 当名称", "模型生成 SQL", "未知意图",
            "错类型", "长名称", "未知类群", "错误日期", "禁止相对日期携带起点", "试图调用工具", "截断 JSON",
        ):
            error = ask(client, question, 502)
            boundary(f"模型输出拒绝：{question}",
                     error["category"] == "model" and "MODEL_PRIVATE_SENTINEL" not in error["detail"])
        boundary("非观鸟和缺少具体动作的写意图明确拒绝，并提示如何改写",
                 "请说明" in ask(client, WRITE, 400)["detail"]
                 and "只支持" in ask(client, "天气怎么样？", 400)["detail"]
                 and "补充" in ask(client, "就那个", 400)["detail"])
        boundary("日期反向和互斥槽拒绝",
                 "开始日期" in ask(client, "反向日期", 400)["detail"]
                 and "分别查询" in ask(client, "同时查家燕和猛禽", 400)["detail"])
        boundary("非法 HTTP 载荷拒绝，包括额外字段、超长、空白、错误类型和混合请求",
                 all(client.post(PATH, json=body).status_code == 422 for body in (
                     {"question": " "}, {"question": "问" * 501}, {"question": 4},
                     {"question": "查询", "confirmed": True},
                     {"question": "查询", "continuation": groups["continuation"]},
                 )))
        boundary("模型超时给固定可恢复信息，且无部分查询",
                 "超时" in ask(client, RETRY, 502)["detail"]
                 and not statements)
        boundary("同问题可重试，执行使用显式只读快照和纯 SELECT",
                 ask(client, RETRY)["status"] == "result"
                 and statements[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                 and all(sql.startswith("SELECT") for sql in statements[1:]))
    finally:
        event.remove(engine, "before_cursor_execute", capture_sql)

    for checks in (t09, t10, t11, t15, boundary):
        checks.report()


def check_browser(browser, base, width, fixture, checks):
    with browser.new_context(viewport={"width": width, "height": 900}, has_touch=width <= 560) as context:
        page = context.new_page()
        page.goto(base)
        nav = page.get_by_role("navigation", name="主导航").get_by_role("link", name="对话查询")
        nav.click()
        page.reload()
        question = page.get_by_role("textbox", name="想查询或修改什么？")
        query = page.get_by_role("button", name="发送", exact=True)
        layout(page, "D1 question", nav, question)
        checks(f"{width}px 导航、刷新与输入可达", query.is_disabled())

        def submit(text):
            question.fill(text)
            query.click()

        submit(LATEST)
        page.get_by_role("heading", name="请选择地点").wait_for()
        place = page.get_by_role("button", name="多摩川 · 地点")
        layout(page, "D1 candidate", place)
        place.press("Enter")
        candidate = page.get_by_role("button", name="多摩川早场 · 2026-10-06 · 多摩川")
        if width <= 560:
            candidate.tap()
        else:
            candidate.click()
        section = page.get_by_role("region", name="我理解为：")
        available = page.get_by_role("region", name="查询结果")
        expect(section).to_contain_text("多摩川早场")
        link = available.get_by_role("link", name="游隼", exact=False)
        expect(link).to_have_attribute("href", f"/observations?observation_id={fixture['main_record']}")
        link.click()
        expect(page.get_by_text("原文：游隼", exact=True)).to_be_visible()
        checks(f"{width}px 地点及经历点选、条件回显和记录详情", True)

        page.goto(f"{base}/dialogue-query")
        submit(REGION)
        expect(section).to_contain_text("2025-09-01 至 2025-11-30")
        expect(section).to_contain_text("东京（含已登记子地点）")
        expect(available.get_by_role("link")).to_have_count(2)
        checks(f"{width}px 实际时段、时区和地区条件", True)

        submit(AMBIGUOUS)
        page.get_by_role("button", name="家燕 · Hirundo rustica").click()
        expect(section).to_contain_text("家燕")
        expect(available.get_by_role("link")).to_have_count(3)
        submit(EMPTY)
        expect(available.get_by_text("没有符合筛选条件的记录")).to_be_visible()
        checks(f"{width}px 物种候选和查询空态", True)

        submit(GROUP_COUNT)
        expect(section).to_contain_text("鸻鹬类（eBird v2026）")
        expect(available.get_by_role("status")).to_have_text("2 种")
        submit(MANY)
        expect(available.get_by_role("status")).to_have_text("23 条")
        expect(available.get_by_role("link")).to_have_count(20)
        page.get_by_role("button", name="加载更多记录").click()
        expect(available.get_by_role("link")).to_have_count(23)
        checks(f"{width}px 聚合和加载更多", True)

        submit(RETRY)
        expect(page.get_by_role("alert")).to_contain_text("超时")
        expect(question).to_have_value(RETRY)
        page.get_by_role("button", name="重试").click()
        expect(available).to_be_visible()
        submit(WRITE)
        expect(page.get_by_role("alert")).to_contain_text("请说明")
        expect(question).to_have_value(WRITE)
        expect(available).to_have_count(0)
        checks(f"{width}px 超时保留原问题与重试，写入拒绝", True)


def main():
    model = FixedModel()
    browser_checks = Checks("D1 Chromium")
    read_only = Checks("D1 数据一致性")
    adapter = Checks("D1 DeepSeek 传输桩")
    with patch("vibirding.llm.deepseek_client.OpenAI") as stub:
        complete = stub.return_value.chat.completions.create
        complete.return_value = SimpleNamespace(choices=[SimpleNamespace(
            finish_reason="stop", message=SimpleNamespace(content='{"kind":"write"}', tool_calls=[]),
        )], usage=None)
        answer = DeepSeekClient(api_key="fixture", json_mode=True).complete([{"role": "user", "content": "JSON"}])
        kwargs = complete.call_args.kwargs
        adapter("JSON 模式、单次请求、有超时和输出上限，未声明工具",
                answer.text == '{"kind":"write"}' and stub.call_args.kwargs["timeout"] == 15.0
                and stub.call_args.kwargs["max_retries"] == 0 and complete.call_count == 1
                and kwargs["response_format"] == {"type": "json_object"} and kwargs["max_tokens"] == 512
                and "tools" not in kwargs)
    adapter.report()
    forbidden = AssertionError("Real providers are forbidden")
    with (
        patch("vibirding.api.app.DeepSeekClient", return_value=model) as provider,
        patch("vibirding.llm.deepseek_client.OpenAI", side_effect=forbidden) as sdk,
        patch.object(DialogueQueryService, "reference_date", return_value=ANCHOR),
        patch.dict(locations.DIALOGUE_PLACE_ALIASES, {"河口": ("多摩川", "荒川")}),
        TemporaryDirectory(prefix="vibirding-d1-") as temporary,
        temporary_schema("v3_d1_dialogue_query") as factory,
    ):
        fixture = seed(factory)
        before = database_content(factory)
        root = Path(temporary)
        media = root / "media"
        app = create_app(session_factory=factory, media_dir=media)
        with serve(app, root / "vite.log") as base, httpx.Client(base_url=base, trust_env=False, timeout=10) as client:
            check_api(client, factory, model, fixture)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                try:
                    for width in BROWSER_WIDTHS:
                        check_browser(browser, base, width, fixture, browser_checks)
                finally:
                    browser.close()
        read_only("API 和浏览器全流程后每张业务表逐行一致，媒体目录为空",
                  before == database_content(factory) and not any(media.iterdir()))
        provider.assert_called_once_with(json_mode=True)
        sdk.assert_not_called()
    browser_checks.report()
    read_only.report()
    print("真实 DeepSeek 调用 0（固定桩专项）")


if __name__ == "__main__":
    main()
