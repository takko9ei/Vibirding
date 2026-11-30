#!/usr/bin/env python3
"""Run T-05–T-07 against synthetic data in PostgreSQL, FastAPI and Chromium."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from check_v2_frontend_acceptance import button, jpeg, serve
from scripts.db_test_support import temporary_schema
from vibirding.api.app import create_app
from vibirding.db.models import ObservationRow, PhotoRow, SessionRow, SpeciesRow

LIST = "/api/observations"
TIMESTAMP = datetime(2026, 9, 15, tzinfo=timezone.utc)
SPECIES = UUID(int=1001)
OTHER_SPECIES = UUID(int=1002)
A, B, C, D, E, F, G, H, I = (UUID(int=number) for number in range(1, 10))
BATCH = UUID(int=1003)
PHOTO = UUID(int=1004)
LABEL = "同名旧鸟"
PLACE = "北岸湿地%_"
DATES = {"date_from": "2026-09-01", "date_to": "2026-09-30"}
COMBINED = {"place": "湿地%_", "species_id": str(SPECIES), **DATES}
PAGING = {"place": "遍历区", "species_id": str(SPECIES), **DATES}
CURSOR_ERROR = {
    "category": "web", "status": "rejected",
    "detail": "分页游标无效，请从第一页重新查询。",
}


def check(results, group, label, condition):
    assert condition, f"{group} {label}"
    results[group] += 1
    print(f"[PASS] {group} {label}", flush=True)


def species_rows():
    return [
        SpeciesRow(
            id=species_id, canonical_chinese_name="名录鸟", scientific_name=scientific,
            taxonomy_source="fixture", taxonomy_key=scientific, aliases=[LABEL],
        )
        for species_id, scientific in ((SPECIES, "Testus alpha"), (OTHER_SPECIES, "Testus beta"))
    ]


def observation(observation_id, count, *, species_id=SPECIES, place=PLACE, obs_date="2026-09-15",
                session_id=None, timestamp=TIMESTAMP):
    return ObservationRow(
        id=observation_id, timestamp=timestamp, place=place, obs_date=obs_date,
        species=LABEL, species_id=species_id, session_id=session_id, count=count,
        raw_note=f"合成观测原文 {count}", source="fixture",
    )


def seed_filters(factory, media_dir):
    rows = [
        observation(A, 1, obs_date=DATES["date_from"], session_id=BATCH),
        observation(B, 2, obs_date=DATES["date_to"], session_id=BATCH),
        observation(C, 3, species_id=OTHER_SPECIES),
        observation(D, 4, species_id=None),
        observation(E, 5, place="北岸湿地XY"),
        observation(F, 6, obs_date="2026-10-01"),
        observation(G, 7, obs_date=None),
        observation(H, 8, obs_date="2026-09-1坏"),
        observation(I, 9, obs_date="unknown"),
    ]
    picture = jpeg("green")
    digest = hashlib.sha256(picture).hexdigest()
    path = media_dir / f"{digest}.jpg"
    path.write_bytes(picture)
    with factory.begin() as session:
        session.add_all(species_rows())
        session.add(SessionRow(id=BATCH, created_at=TIMESTAMP, raw_text="合成批次原文", status="completed"))
        session.flush()
        session.add_all(rows)
        session.flush()
        session.add(PhotoRow(
            id=PHOTO, content_hash=digest, storage_path=str(path), original_filename="fixture.jpg",
            mime_type="image/jpeg", size_bytes=len(picture), session_id=BATCH, observation_id=A,
        ))
    return picture


def listed(client, **params):
    response = client.get(LIST, params=params)
    assert response.status_code == 200, (params, response.text)
    body = response.json()
    assert set(body) == {"items", "next_cursor", "has_more"}, body
    if body["has_more"] is True:
        assert isinstance(body["next_cursor"], str) and body["next_cursor"], body
    else:
        assert body["has_more"] is False and body["next_cursor"] is None, body
    return body


def ids(body):
    return [UUID(row["observation_id"]) for row in body["items"]]


def query(url):
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def deep_link(base, filters, observation_id=None):
    params = {**filters}
    if observation_id is not None:
        params["observation_id"] = str(observation_id)
    return f"{base}/observations?{urlencode(params)}"


def browser_context(browser, base, width=1024):
    context = browser.new_context(viewport={"width": width, "height": 900}, has_touch=width == 360)
    context.route("**/*", lambda route: (
        route.continue_() if route.request.url.startswith(f"{base}/") else route.abort()
    ))
    return context


def filter_api(client, results):
    def verify(label, condition):
        check(results, "T-05", label, condition)

    canonical = listed(client, **COMBINED)
    verify("规范 ID、地点字面子串及日期交集精确", ids(canonical) == [H, B, A])
    verify("日期两端包含，缺日期及区间外坏日期排除", [
        row["obs_date"] for row in canonical["items"]
    ] == ["2026-09-1坏", DATES["date_to"], DATES["date_from"]])
    verify("同名不同 ID 仅匹配自己的记录", ids(listed(
        client, **{**COMBINED, "species_id": str(OTHER_SPECIES)},
    )) == [C])
    labels = listed(client, place=COMBINED["place"], species="同名", **DATES)
    verify("展示标签模式同时兼容有 ID 与无 ID 的旧记录", ids(labels) == [H, D, C, B, A]
           and [(item["species_label"], item["species_id"]) for item in labels["items"]]
           == [(LABEL, str(SPECIES)), (LABEL, None), (LABEL, str(OTHER_SPECIES)),
               (LABEL, str(SPECIES)), (LABEL, str(SPECIES))])
    verify("规范 ID 与展示标签仍为交集，历史标签原样", (
        listed(client, **COMBINED, species="同名") == canonical
        and ids(listed(client, **COMBINED, species="名录鸟")) == []
        and all(item["species_label"] == LABEL for item in canonical["items"])
    ))
    verify("清除日期条件恢复缺日期及坏日期", ids(listed(
        client, place=COMBINED["place"], species_id=str(SPECIES),
    )) == [I, H, G, F, B, A])
    verify("UUID 格式错误返回 422，未知 UUID 返回空页", (
        client.get(LIST, params={"species_id": "bad-uuid"}).status_code == 422
        and listed(client, species_id=str(UUID(int=999))) == {
            "items": [], "next_cursor": None, "has_more": False,
        }
    ))
    verify("清除全部筛选恢复全部九条", ids(listed(client)) == [I, H, G, F, E, D, C, B, A])


def filter_browser(page, base, results):
    page.goto(deep_link(base, {"place": COMBINED["place"], "species": "同名", **DATES}))
    form = page.get_by_role("form", name="筛选观察记录")
    rows = page.locator(".observation-row")
    expect(rows).to_have_count(5)
    expect(rows.get_by_text("自由标签", exact=True)).to_have_count(1)
    expect(rows.get_by_text("规范物种", exact=True)).to_have_count(4)
    expect(form.get_by_label("鸟种")).to_have_value("同名")
    expect(form.get_by_label("地点")).to_have_value(COMBINED["place"])
    expect(form.get_by_label("开始日期")).to_have_value(DATES["date_from"])
    expect(form.get_by_label("结束日期")).to_have_value(DATES["date_to"])
    check(results, "T-05", "展示标签深链恢复条件，列表区分两类身份", True)

    button(form, "查找规范物种").click()
    candidates = form.get_by_role("group", name="规范物种候选")
    expect(candidates.get_by_role("button")).to_have_count(2)
    candidates.get_by_role("button", name="名录鸟 Testus alpha").click()
    button(form, "筛选").click()
    expect(rows).to_have_count(3)
    expect(rows.get_by_text(LABEL, exact=True)).to_have_count(3)
    expect(rows.get_by_text("规范物种", exact=True)).to_have_count(3)
    expected = {**COMBINED, "species_name": "名录鸟 · Testus alpha"}
    check(results, "T-05", "从两个同名名录候选中按学名选择，URL 保留规范 ID", query(page.url) == expected)
    page.reload()
    expect(rows).to_have_count(3)
    expect(form.get_by_text("规范物种：名录鸟 · Testus alpha")).to_be_visible()
    button(form, "清除筛选").click()
    expect(rows).to_have_count(9)
    check(results, "T-05", "刷新保留规范筛选，清除后九条全回", not query(page.url))


def seed_pagination(factory):
    originals = [UUID(int=20_000 + number) for number in range(1, 136)]
    with factory.begin() as session:
        session.add_all(species_rows())
        session.flush()
        session.add_all(
            observation(observation_id, number, place=PAGING["place"],
                        timestamp=TIMESTAMP if number > 1 else TIMESTAMP.replace(day=30))
            for number, observation_id in enumerate(originals, 1)
        )
        session.add_all([
            observation(UUID(int=30_001), 1, place=PAGING["place"], species_id=OTHER_SPECIES),
            observation(UUID(int=30_002), 1, place=PAGING["place"], obs_date="2026-10-01"),
            observation(UUID(int=30_003), 1),
        ])
    return list(reversed(originals))


def walk(client, expected, first_page):
    found = []
    sizes = []
    remaining = expected
    page = first_page
    while True:
        batch = ids(page)
        assert batch == remaining[:20], (sizes, batch, remaining[:20])
        found.extend(batch)
        sizes.append(len(batch))
        remaining = remaining[len(batch):]
        assert page["has_more"] is bool(remaining), (sizes, page)
        if not remaining:
            return found, sizes
        page = listed(client, **PAGING, limit=20, cursor=page["next_cursor"])


def pagination_api(client, factory, originals, results):
    def verify(label, condition):
        check(results, "T-06", label, condition)

    first_page = listed(client, **PAGING, limit=20)
    found, sizes = walk(client, originals, first_page)
    verify("静态遍历 7 页，135 个原始 UUID 各一次",
           found == originals and len(set(found)) == 135 and sizes == [20] * 6 + [15])
    print("T-06 静态逐页 UUID", json.dumps([
        [str(value) for value in found[start:start + 20]] for start in range(0, 135, 20)
    ]), flush=True)
    oldest = client.get(f"{LIST}/{found[-1]}")
    verify("最旧记录详情可按 UUID 打开", oldest.status_code == 200
           and oldest.json()["observation_id"] == str(originals[-1])
           and oldest.json()["raw_note"] == "合成观测原文 1")
    cursor = first_page["next_cursor"]
    changed = {
        "place": "另一个地点", "species_id": str(OTHER_SPECIES), "species": "名录鸟",
        "date_from": "2026-09-02", "date_to": "2026-09-29",
    }
    for field, value in changed.items():
        response = client.get(LIST, params={**PAGING, field: value, "cursor": cursor})
        verify(f"改变 {field} 后旧游标明确返回 400", (response.status_code, response.json()) == (400, CURSOR_ERROR))
    differently_sized = listed(client, **{**PAGING, "place": f" {PAGING['place']} "}, limit=7, cursor=cursor)
    verify("等价规范化条件及改变页大小可继续", ids(differently_sized) == originals[20:27])
    payload = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    payload[0] = 2
    unknown_version = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    for label, token in (("空", ""), ("损坏", "!"), ("未知版本", unknown_version)):
        response = client.get(LIST, params={**PAGING, "cursor": token})
        verify(f"{label}游标返回 400", (response.status_code, response.json()) == (400, CURSOR_ERROR))

    inserted = UUID(int=40_001)
    with factory.begin() as session:
        session.add(observation(inserted, 136, place=PAGING["place"]))
    found, sizes = walk(client, originals, first_page)
    verify("读完首页后插入更新记录，原始 135 个 UUID 仍各一次", (
        found == originals and len(set(found)) == 135 and inserted not in found and sizes == [20] * 6 + [15]
    ))
    expected = [inserted, *originals]
    first_after_insert = listed(client, **PAGING, limit=20)
    verify("重新打开首页可看到插入记录", ids(first_after_insert) == expected[:20])
    deleted = [expected[1], expected[19]]
    for observation_id in deleted:
        assert client.delete(f"{LIST}/{observation_id}").status_code == 204
    found, sizes = walk(client, expected, first_after_insert)
    survivors = [observation_id for observation_id in found if observation_id not in deleted]
    verify("删除两条已读记录含游标边界，剩余 134 个 UUID 无重无漏", (
        found == expected and len(set(found)) == 136 and len(survivors) == len(set(survivors)) == 134
        and survivors == [observation_id for observation_id in expected if observation_id not in deleted]
        and sizes == [20] * 6 + [16]
    ))
    verify("两条已读记录确实已删，后续 116 个 UUID 保持原顺序", (
        all(client.get(f"{LIST}/{value}").status_code == 404 for value in deleted)
        and found[20:] == expected[20:] and len(found[20:]) == 116
    ))


def pagination_browser(page, base, oldest_id, results):
    page.goto(deep_link(base, PAGING))
    rows = page.locator(".observation-row")
    counts = rows.locator(".observation-row__facts strong")
    first_url = page.url
    second_url = None
    next_button = button(page, "下一页")
    for end in range(135, 0, -20):
        if end != 135:
            next_button.click()
        expect(counts).to_have_text([f"{number} 只" for number in range(end, max(0, end - 20), -1)])
        if end == 115:
            second_url = page.url
            page.go_back()
            expect(page).to_have_url(first_url)
            expect(counts.first).to_have_text("135 只")
            page.go_forward()
            expect(page).to_have_url(second_url)
            page.reload()
            expect(counts.first).to_have_text("115 只")
            button(page, "上一页").click()
            expect(counts.first).to_have_text("135 只")
            next_button.click()
            expect(page).to_have_url(second_url)
            expect(counts.first).to_have_text("115 只")
    expect(next_button).to_have_count(0)
    rows.filter(has=page.get_by_text("1 只", exact=True)).click()
    expect(page.locator(".detail-note")).to_contain_text("合成观测原文 1")
    params = query(page.url)
    check(results, "T-06", "Chromium 遍历 135 条并打开最旧详情，后退、前进、刷新及上一页通过",
          params.get("observation_id") == str(oldest_id) and bool(params.get("cursor")))
    page.goto(deep_link(base, {**PAGING, "place": "其他地点", "cursor": params["cursor"]}))
    expect(page.get_by_text("分页游标无效，请从第一页重新查询。", exact=False)).to_be_visible()
    button(page, "回到第一页").click()
    expect(page.get_by_text("没有符合筛选条件的记录")).to_be_visible()
    check(results, "T-06", "失效游标的页面可回到当前筛选第一页", query(page.url) == {**PAGING, "place": "其他地点"})


def management_browser(page, base, factory, picture, results):
    def verify(label, condition):
        check(results, "T-07", label, condition)

    def details(observation_id):
        response = page.request.get(f"{base}{LIST}/{observation_id}")
        assert response.status == 200, response.text()
        return response.json()

    def select_b_behind_dialog():
        # Native dialogs block pointer input. Dispatch the row action to simulate a background selection.
        b_row.evaluate("(row) => row.click()")
        expect(page.locator(".detail-note p")).to_have_text("合成观测原文 2")
        assert query(page.url)["observation_id"] == str(B)

    a_url = deep_link(base, COMBINED, A)
    page.goto(a_url)
    a_row = page.locator(".observation-row").filter(has=page.get_by_text("1 只", exact=True))
    b_row = page.locator(".observation-row").filter(has=page.get_by_text("2 只", exact=True))
    expect(a_row).to_have_attribute("aria-current", "true")
    expect(page.locator(".detail-note p")).to_have_text("合成观测原文 1")
    expect(page.locator(".detail-session")).to_contain_text("合成批次原文")
    page.reload()
    expect(page.locator(".detail-note p")).to_have_text("合成观测原文 1")
    button(page, "返回列表").click()
    expect(a_row).to_be_focused()
    expect(a_row).to_have_attribute("aria-current", "true")
    verify("直开 A、刷新及返回列表均保留精确选择与已应用条件",
           query(page.url) == {**COMBINED, "observation_id": str(A), "view": "list"})
    page.reload()
    expect(a_row).to_have_attribute("aria-current", "true")
    a_row.click()
    expect(page).to_have_url(a_url)

    before_a, before_b = details(A), details(B)
    assert before_a["species_id"] == before_b["species_id"] == str(SPECIES)
    assert before_a["species_label"] == before_b["species_label"] == LABEL
    assert before_a["place"] == before_b["place"] == PLACE
    button(page, "编辑记录").click()
    edit = page.get_by_role("dialog", name="编辑观察记录")
    edit.get_by_label("行为").fill("A 表单修改")
    select_b_behind_dialog()
    with page.expect_response(lambda response: response.request.method == "PATCH") as saved:
        button(edit, "保存修改").click()
    expect(edit).to_have_count(0)
    updated_a = details(A)
    verify("背景换选 B 后只 PATCH A，保存未改动的历史标签",
           saved.value.status == 200 and saved.value.url == f"{base}{LIST}/{A}"
           and "species_id" not in saved.value.request.post_data_json
           and "species_label" not in saved.value.request.post_data_json
           and updated_a == {**before_a, "behavior": "A 表单修改", "version": before_a["version"] + 1}
           and details(B) == before_b)

    page.goto(a_url)
    button(page, "编辑记录").click()
    edit.get_by_label("行为").fill("过期表单")
    external = page.request.patch(
        f"{base}{LIST}/{A}", data={"version": updated_a["version"], "behavior": "另一客户端的新值"},
    )
    assert external.status == 200, external.text()
    with page.expect_response(lambda response: response.request.method == "PATCH") as stale:
        button(edit, "保存修改").click()
    expect(edit.get_by_text("记录已更新，请刷新")).to_be_visible()
    expect(edit.get_by_label("行为")).to_have_value("过期表单")
    expect(button(edit, "保存修改")).to_be_disabled()
    verify("另一客户端先 PATCH，旧表单收到 409 并保留输入，数据库留新值",
           stale.value.status == 409 and details(A) == external.json() and details(B) == before_b)
    button(edit, "刷新记录").click()
    expect(edit).to_have_count(0)
    expect(page.locator(".detail-facts")).to_contain_text("另一客户端的新值")

    before_delete = details(A)
    photo_url = before_delete["photos"][0]["url"]
    assert page.request.get(f"{base}{photo_url}").body() == picture
    deletes = []
    page.on("request", lambda request: deletes.append(request.url) if request.method == "DELETE" else None)
    button(page, "删除记录").click()
    confirm = page.get_by_role("alertdialog")
    expect(confirm.get_by_text(str(A), exact=False)).to_be_visible()
    button(confirm, "取消").click()
    expect(confirm).to_have_count(0)
    verify("取消删除未发写请求，A/B、批次和照片完整保留", (
        not deletes and details(A) == before_delete and details(B) == before_b
        and page.request.get(f"{base}{photo_url}").body() == picture
        and query(page.url) == {**COMBINED, "observation_id": str(A)}
    ))
    button(page, "删除记录").click()
    select_b_behind_dialog()
    expect(confirm.get_by_text(str(A), exact=False)).to_be_visible()
    button(confirm, "确认删除这条记录").click()
    expect(confirm).to_have_count(0)
    expect(page.get_by_text("记录已删除", exact=False)).to_be_visible()
    with factory() as session:
        photo = session.get(PhotoRow, PHOTO)
        batch = session.get(SessionRow, BATCH)
        verify("确认只删弹层所示 A，B、原图和来源仍可查", (
            deletes == [f"{base}{LIST}/{A}"] and page.request.get(f"{base}{LIST}/{A}").status == 404
            and details(B) == before_b and query(page.url)["observation_id"] == str(B)
            and photo is not None and photo.observation_id is None and photo.session_id == BATCH
            and batch is not None and batch.raw_text == "合成批次原文"
            and page.request.get(f"{base}{photo_url}").body() == picture
        ))


def mobile_detail(page, base, results):
    # B remains reachable even when the current list filters select no rows.
    outside_list = {**COMBINED, "place": "不匹配地点"}
    page.goto(deep_link(base, outside_list, B))
    detail = page.get_by_role("dialog", name="记录详情")
    expect(detail.get_by_text("合成观测原文 2")).to_be_visible()
    button(detail, "关闭记录详情").tap()
    expect(detail).to_have_count(0)
    page.reload()
    expect(page.get_by_text("没有符合筛选条件的记录")).to_be_visible()
    expect(detail).to_have_count(0)
    button(page, "查看所选记录").tap()
    expect(detail.get_by_text("合成观测原文 2")).to_be_visible()
    page.go_back()
    expect(detail).to_have_count(0)
    check(results, "T-07", "360px 直开页外详情，关闭、刷新及浏览器后退仍保留选择", (
        query(page.url) == {**outside_list, "observation_id": str(B), "view": "list"}
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="Path to a local Chromium binary")
    args = parser.parse_args()
    results = Counter()
    with sync_playwright() as playwright, TemporaryDirectory(prefix="vibirding-c2-") as scratch:
        root = Path(scratch)
        browser = playwright.chromium.launch(executable_path=args.chromium)
        try:
            with temporary_schema("v3_c2_filters") as factory:
                media = root / "filter-media"
                app = create_app(session_factory=factory, media_dir=media)
                picture = seed_filters(factory, media)
                with TestClient(app) as client:
                    filter_api(client, results)
                with serve(app, root / "filter-vite.log") as base:
                    with browser_context(browser, base) as context:
                        page = context.new_page()
                        filter_browser(page, base, results)
                        management_browser(page, base, factory, picture, results)
                    with browser_context(browser, base, width=360) as context:
                        mobile_detail(context.new_page(), base, results)
            with temporary_schema("v3_c2_paging") as factory:
                app = create_app(session_factory=factory, media_dir=root / "paging-media")
                originals = seed_pagination(factory)
                with serve(app, root / "paging-vite.log") as base:
                    with browser_context(browser, base) as context:
                        pagination_browser(context.new_page(), base, originals[-1], results)
                with TestClient(app) as client:
                    pagination_api(client, factory, originals, results)
        finally:
            browser.close()
    for name, expected in {"T-05": 11, "T-06": 17, "T-07": 6}.items():
        assert results[name] == expected, (name, results[name], expected)
        print(f"{name}: {results[name]}/{expected} passed")


if __name__ == "__main__":
    main()
