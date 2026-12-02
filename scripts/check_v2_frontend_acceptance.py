#!/usr/bin/env python
"""3.12 browser acceptance against Vite, Uvicorn and an isolated PostgreSQL schema."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import uvicorn
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import func, select, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.db_test_support import temporary_schema  # noqa: E402
from vibirding.api.app import create_app  # noqa: E402
from vibirding.db.models import ObservationRow, PhotoRow, SessionRow  # noqa: E402
from vibirding.db.session import build_engine  # noqa: E402
from vibirding.llm.mock import MockClient  # noqa: E402
from vibirding.schemas import (  # noqa: E402
    BirdIdCandidate, BirdIdResult, ModelResponse, SpeciesCatalogEntry, ToolCall,
)
from vibirding.services.assembly import ParseAssemblyService  # noqa: E402
from vibirding.services.matching import DryRunMatchingService  # noqa: E402
from vibirding.services.parse import PhotoPreprocessService, TextSplitService  # noqa: E402
from vibirding.services.media import MediaPaths  # noqa: E402
from vibirding.services.preview import ParsePreviewService  # noqa: E402
from vibirding.services.taxonomy import TaxonomyService  # noqa: E402

SCHEMA_PREFIX = "frontend_acceptance"
BROWSER_WIDTHS = (1440, 1024, 736, 390, 360)
LAYOUT_EDGES = (851, 850, 561, 560)
GREY = ("灰喜鹊", "Cyanopica cyanus", "azwmag1")
CORMORANT = ("普通鸬鹚", "Phalacrocorax carbo", "grecor")
SWALLOW = ("家燕", "Hirundo rustica", "barswa")


def jpeg(color: str) -> bytes:
    with BytesIO() as output:
        Image.new("RGB", (24, 16), color).save(output, "JPEG")
        return output.getvalue()


class FixedBirdIdentifier:
    def __init__(self, fixtures):
        self.fixtures = fixtures

    def identify(self, path: str) -> BirdIdResult:
        name, scientific_name, key = self.fixtures[Path(path).read_bytes()]
        return BirdIdResult(status="identified", targets=[[
            BirdIdCandidate(
                species_label=name, scientific_name=scientific_name,
                confidence=98, provider_candidate_id=key,
            ),
        ]])


def split(place, *species):
    return ModelResponse(
        tool_calls=[ToolCall(
            id="offline-split", name="return_text_split", input={
                "shared_context": {"place": place, "obs_date": "2026-09-07", "time_of_day": "上午"},
                "observations": [
                    {"species_label": name, "count": 3, "raw_note": f"看见{name}"}
                    for name, _, _ in species
                ],
            },
        )],
        stop_reason="tool_use",
    )


def counts(factory):
    with factory() as session:
        return tuple(session.scalar(select(func.count()).select_from(model))
                     for model in (ObservationRow, SessionRow, PhotoRow))


def acceptance_schemas():
    engine = build_engine()
    try:
        with engine.connect() as connection:
            return set(connection.scalars(text(
                "SELECT schema_name FROM information_schema.schemata "
                "WHERE starts_with(schema_name, 'frontend_acceptance_')"
            )))
    finally:
        engine.dispose()


@contextmanager
def serve(app, logs):
    vite = None
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(2048)
        api_port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=2))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            base = f"http://127.0.0.1:{port}"
            with logs.open("w+") as output:
                vite = subprocess.Popen(
                    ["node", "node_modules/vite/bin/vite.js", "--port", str(port), "--strictPort"],
                    cwd=ROOT / "frontend",
                    env={**os.environ, "VITE_API_TARGET": f"http://127.0.0.1:{api_port}"},
                    stdout=output, stderr=subprocess.STDOUT,
                )
                with httpx.Client(trust_env=False, timeout=0.5) as client:
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline and vite.poll() is None and thread.is_alive():
                        try:
                            if client.get(f"{base}/api/observations?limit=1").status_code == 200:
                                break
                        except httpx.TransportError:
                            pass
                        time.sleep(0.05)
                    else:
                        output.seek(0)
                        raise RuntimeError(f"Vite/Uvicorn startup failed\n{output.read()}")
                yield base
        finally:
            if vite is not None and vite.poll() is None:
                vite.terminate()
                try:
                    vite.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    vite.kill()
                    vite.wait()
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive(), "Uvicorn did not stop"
            assert vite is None or vite.poll() is not None, "Vite did not stop"


def layout(page, stage, *controls):
    width, scroll_width = page.evaluate(
        "() => [innerWidth, Math.max(document.body.scrollWidth, document.documentElement.scrollWidth)]"
    )
    assert scroll_width <= width, f"{stage}: {scroll_width}px scroll width at {width}px"
    for control in controls:
        expect(control).to_be_visible()
        control.scroll_into_view_if_needed()
        box = control.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= width, (stage, box)
        control.click(trial=True)


def focus(control):
    expect(control).to_be_focused()
    assert control.evaluate("""el => {
        const style = getComputedStyle(el);
        return el.matches(':focus-visible') &&
            (style.outlineStyle !== 'none' || style.boxShadow !== 'none');
    }"""), "Missing visible keyboard focus"


def button(scope, name):
    return scope.get_by_role("button", name=name, exact=True)


def visual_spec(page, issues, stage, *, long_text="", grid=None):
    failures = page.evaluate("""({longText, grid}) => {
        const failures = [];
        const check = (ok, message) => { if (!ok) failures.push(message); };
        const visible = (el) => el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
        const each = (selector, fn) => [...document.querySelectorAll(selector)].filter(visible).forEach(fn);
        const style = getComputedStyle;
        const size = (el) => parseFloat(style(el).fontSize);
        const bounds = (el) => el.getBoundingClientRect();
        const label = (el) => el.className || el.getAttribute('type') || el.tagName;
        const main = 'body, h1, h2, h3, main p, .dialog p, .observation-row__main > strong';
        const tags = '.field-label, label > span, .top-nav__link, .help-button, .steps__item, ' +
            '.count-badge, .source-badge, .photo-drop small, .status-label, .photo-tile__actions button, ' +
            '.detail-facts dt, .detail-session > span, .detail-flags span, .confirm-bar span, ' +
            '.draft-photos span, .draft-meta, .write-result li span, .detail-photo-grid figcaption, ' +
            '.species-options button span, .species-picker small';
        const inputs = 'input:not(.visually-hidden), textarea, select';
        const targets = inputs + ', button, a[href], .outing-memo summary';
        for (const [selector, minimum, name] of [[main, 16, '正文'], [tags, 14, '标签'], [inputs, 16, '输入']]) {
            each(selector, el => check(size(el) >= minimum, `${name} ${label(el)} ${size(el)}px < ${minimum}px`));
        }
        if (innerWidth <= 560) {
            each(targets, el => {
                const {width, height} = bounds(el);
                check(width >= 44 && height >= 44, `触控 ${label(el)} ${width}×${height}px < 44×44px`);
            });
            each('.confirm-bar__actions, .dialog__actions, .filters__actions', el => {
                const children = [...el.children].filter(visible);
                for (const child of children) {
                    check(Math.abs(bounds(el).width - bounds(child).width) <= 1,
                        `全宽操作 ${label(child)}`);
                }
                check(children.every((child, i) => !i || bounds(child).top >= bounds(children[i - 1]).bottom),
                    `竖排操作 ${label(el)}`);
            });
            each('.detail-panel--mobile-open', el => check(Math.abs(bounds(el).width - innerWidth) <= 1,
                '移动详情层未铺满视口'));
        }
        const transparent = 'rgba(0, 0, 0, 0)';
        each('.button, .help-button, .top-nav__link, .steps__item, .observation-row, .species-options button, .photo-drop', el => {
            check(style(el).backgroundColor === transparent, `操作或选中项出现填色 ${label(el)}`);
        });
        each('.top-nav__link--active, .steps__item--active', el => {
            const css = style(el);
            check(css.borderBottomColor === css.color && parseFloat(css.borderBottomWidth) === 1 &&
                Number(css.fontWeight) >= 700, `当前项缺少细线或字重 ${label(el)}`);
        });
        each('.observation-row--selected', el => {
            const css = getComputedStyle(el, '::before');
            check(parseFloat(css.borderInlineStartWidth) === 2 && css.borderInlineStartColor === style(el).color &&
                el.getAttribute('aria-current') === 'true', '选中记录缺少细线或当前状态');
        });
        each('.site-header, .panel, .filters, .draft-card, .confirm-bar, .dialog', el => {
            const css = style(el);
            const borders = [css.borderTopWidth, css.borderRightWidth, css.borderBottomWidth, css.borderLeftWidth];
            check(borders.every(width => parseFloat(width) <= 2), `容器出现粗边框 ${label(el)}`);
            check(css.boxShadow === 'none', `容器出现阴影 ${label(el)}`);
        });
        each('.outing-list:not(.outing-batches) > li, .outing-create, .outing-section', el => {
            const css = style(el);
            check(css.borderTopWidth === '1px' && css.borderTopColor === 'rgb(212, 215, 202)' &&
                css.borderLeftWidth === '0px' && css.borderRightWidth === '0px', '经历分隔线未使用 Fieldnotes 细线');
        });
        if (grid) {
            const columns = (selector) => style(document.querySelector(selector)).gridTemplateColumns.split(' ').map(parseFloat);
            const widths = columns(grid);
            if (innerWidth > 850) {
                const ratio = widths[0] / (widths[0] + widths[1]);
                const expected = grid === '.capture-grid' ? 0.40 : 0.65;
                check(widths.length === 2 && Math.abs(ratio - expected) <= 0.02, `双栏比例 ${grid} ${widths}`);
            } else {
                check(widths.length === 1, `单列 ${grid} ${widths}`);
            }
            if (grid === '.records-grid') {
                const filters = bounds(document.querySelector('.filters'));
                const records = bounds(document.querySelector('.records-panel'));
                const heading = bounds(document.querySelector('#observations-title'));
                check(Math.abs(filters.left - records.left) <= 1 && Math.abs(heading.left - records.left) <= 1,
                    '观察记录页标题、筛选和列表的左边界未对齐');
                check(filters.bottom < records.top, '筛选未位于结果上方');
                if (innerWidth <= 850) {
                    check(columns('.filters').length === (innerWidth <= 560 ? 1 : 2), '窄屏筛选列数');
                }
            }
            const nav = bounds(document.querySelector('.top-nav'));
            const brand = bounds(document.querySelector('.brand'));
            check(innerWidth > 850 ? nav.top < brand.bottom : nav.top >= brand.bottom, '顶部导航未按断点重排');
        }
        if (longText) {
            each(longText, el => {
                const old = el.textContent;
                el.textContent = '长地点或物种名称'.repeat(8) + 'UnbrokenText'.repeat(12) + '.jpg';
                try {
                    const range = document.createRange();
                    range.selectNodeContents(el);
                    const owner = el.closest('.draft-card, .photo-tile, .observation-row, .detail-panel, .dialog');
                    const container = bounds(owner);
                    const scrollRoom = owner.matches('.detail-panel--mobile-open, .dialog')
                        ? owner.scrollHeight - owner.clientHeight : 0;
                    const rects = [...range.getClientRects()];
                    check(rects.length > 1 && el.scrollWidth <= el.clientWidth + 1 && rects.every(rect =>
                        rect.left >= container.left - 1 && rect.right <= container.right + 1 &&
                        rect.top >= container.top - owner.scrollTop - 1 &&
                        rect.bottom <= container.bottom + scrollRoom - owner.scrollTop + 1),
                    `长文本 ${label(el)} 被裁切或超出容器`);
                    if (el.matches('.draft-card__header h3')) {
                        const badge = bounds(el.closest('header').querySelector('.source-badge'));
                        check(rects.every(rect => rect.right <= badge.left + 1 || rect.bottom <= badge.top + 1 ||
                            rect.top >= badge.bottom - 1), '草稿物种与来源标签重叠');
                    }
                    check(document.documentElement.scrollWidth <= innerWidth, `长文本 ${label(el)} 引起页面横向溢出`);
                } finally {
                    el.textContent = old;
                }
            });
        }
        return failures;
    }""", {"longText": long_text, "grid": grid})
    issues.extend(f"{stage}: {message}" for message in failures)


def design_tokens(page, issues):
    failures = page.evaluate("""() => {
        const palette = {
            '--color-paper': '#f8f7ef', '--color-ink': '#202821', '--color-line': '#d4d7ca',
        };
        const root = getComputedStyle(document.documentElement);
        const mismatchedColors = Object.entries(palette)
            .filter(([token, color]) => root.getPropertyValue(token).trim().toLowerCase() !== color)
            .map(([token, color]) => `${token} 应为 ${color}`);
        const tokenStyles = {
            body: {'background-color': '--color-paper', color: '--color-ink'},
            ':root': {'font-family': '--font-body'},
            h1: {'font-family': '--font-display'},
            '.page-shell': {width: '--page-max', 'padding-block': '--space-6'},
            '.topbar': {width: '--page-gutter'},
            '.site-header': {'border-bottom': '--rule'},
            '.button': {'min-height': '--target-min', 'text-decoration-color': '--color-control'},
            '.button--primary': {'border-color': '--color-control'},
            ':focus-visible': {outline: '--color-focus'},
            '.top-nav__link--active': {'border-bottom-color': '--color-ink'},
            '.steps__item--active': {'border-bottom-color': '--color-ink'},
            '.observation-row--selected::before': {'border-inline-start': '--color-ink'},
            '.source-badge': {color: '--color-muted'},
            '.write-result': {'border-top': '--result-color'},
            '.write-result--failed': {'--result-color': '--color-danger-text'},
            '.write-result--partial': {'--result-color': '--color-warning'},
        };
        const flatten = (rules) => [...rules].flatMap(rule => [
            ...(rule.selectorText && rule.style ? [rule] : []),
            ...(rule.cssRules ? flatten(rule.cssRules) : []),
        ]);
        const rules = [...document.styleSheets].flatMap(sheet => flatten(sheet.cssRules));
        const missing = Object.entries(tokenStyles).flatMap(([selector, entries]) =>
            Object.entries(entries).filter(([property, token]) =>
                !rules.some(rule => rule.selectorText?.split(',').map(s => s.trim()).includes(selector) &&
                    rule.style.getPropertyValue(property).includes(`var(${token})`)))
                .map(([property, token]) => `${selector} ${property} 未使用 ${token}`));
        const rawColors = rules.filter(rule => rule.selectorText && rule.selectorText !== ':root' &&
            /#[\\da-f]{3,8}\\b|(?:rgb|hsl)a?\\(/i.test(rule.style.cssText));
        return [...mismatchedColors, ...missing, ...rawColors.map(rule => `${rule.selectorText} 使用未集中管理的颜色值`)];
    }""")
    issues.extend(f"设计 token: {message}" for message in failures)


def responsive_edges(page, issues, grid):
    viewport = page.viewport_size
    if viewport["width"] != BROWSER_WIDTHS[0]:
        return
    try:
        for width in LAYOUT_EDGES:
            page.set_viewport_size({"width": width, "height": viewport["height"]})
            layout(page, f"{grid} 断点 {width}px")
            visual_spec(page, issues, f"{grid} 断点 {width}px", grid=grid)
    finally:
        page.set_viewport_size(viewport)


def project_help(page, base, mobile, issues):
    page.goto(base)
    brand = page.get_by_role("link", name="Vibirding 首页")
    expect(brand.locator("svg path").first).to_be_attached()
    nav = page.get_by_role("navigation", name="主导航")
    expect(nav.get_by_role("link")).to_have_count(5)
    expect(nav.get_by_role("link", name="生涯清单")).to_have_attribute("href", "/life-list")
    expect(nav.get_by_role("link", name="经历")).to_have_attribute("href", "/outings")
    expect(nav.get_by_role("link", name="对话查询")).to_have_attribute("href", "/dialogue-query")
    help_button = button(page, "帮助")
    layout(page, "顶部品牌和导航", brand, *nav.get_by_role("link").all(), help_button)
    help_button.press("Enter")
    dialog = page.get_by_role("dialog", name="关于 Vibirding")
    close = button(dialog, "关闭")
    focus(close)
    expect(dialog.get_by_text("v2.0", exact=False)).to_be_visible()
    expect(dialog.get_by_text("PostgreSQL", exact=False)).to_be_visible()
    expect(dialog.get_by_text("DeepSeek", exact=False)).to_be_visible()
    visual_spec(page, issues, "帮助")
    page.keyboard.press("Tab")
    focus(close)
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    focus(help_button)
    if mobile:
        help_button.tap()
        close.tap()
    else:
        help_button.click()
        close.click()
    expect(dialog).to_have_count(0)
    assert page.url == f"{base}/"


def capture(page, base, factory, photos, requests, issues):
    page.goto(base)
    note = page.get_by_label("观察笔记")
    upload = page.get_by_label("选择照片")
    insert = page.get_by_role("button", name="插入照片", exact=False)
    organise = page.get_by_role("button", name="整理观察笔记", exact=False)

    nav = page.get_by_role("navigation", name="主导航")
    navigation = nav.get_by_role("link", name="记一笔")
    page.get_by_role("link", name="Vibirding 首页").press("Tab")
    focus(navigation)
    for control in (
        nav.get_by_role("link", name="观察记录"), nav.get_by_role("link", name="生涯清单"),
        nav.get_by_role("link", name="经历"), nav.get_by_role("link", name="对话查询"),
        button(page, "帮助"), note, insert,
    ):
        page.keyboard.press("Tab")
        focus(control)
    page.keyboard.press("Shift+Tab")
    focus(note)
    layout(page, "记一笔/初始", note, insert)
    visual_spec(page, issues, "记一笔/初始", grid=".capture-grid")
    responsive_edges(page, issues, ".capture-grid")
    design_tokens(page, issues)

    def preview(number):
        organise.click()
        confirm = button(page, f"确认写入 {number} 条")
        expect(confirm).to_be_enabled()
        return confirm

    def write(confirm, expected_counts, title="全部写入完成"):
        confirm.click()
        expect(page.get_by_role("heading", name=title)).to_be_visible()
        assert counts(factory) == expected_counts

    def reset():
        button(page, "记录下一次观察").click()
        expect(note).to_have_value("")

    note.fill("在文本公园看见灰喜鹊")
    confirm = preview(1)
    assert counts(factory) == (0, 0, 0)
    post_path = f"{base}/api/observations"
    interrupted = []

    def drop_committed_response(route):
        assert route.request.method == "POST"
        response = route.fetch()
        assert response.status == 201
        interrupted.append((route.request.post_data_json, response.json()))
        route.abort("failed")

    page.route(post_path, drop_committed_response, times=1)
    confirm.click()
    expect(page.get_by_text("这批记录可能已提交", exact=False)).to_be_visible()
    assert counts(factory) == (1, 1, 0)
    expect(note).to_be_disabled()
    with page.expect_response(lambda response: response.url == post_path and response.request.method == "POST") as retry:
        button(page, "重试确认写入").click()
    first_request, first_result = interrupted[0]
    assert first_request["client_token"] and retry.value.request.post_data_json == first_request
    assert retry.value.status == 201 and retry.value.json() == first_result
    expect(page.get_by_role("heading", name="全部写入完成")).to_be_visible()
    assert counts(factory) == (1, 1, 0)
    reset()

    upload.set_input_files({"name": "photo-only.jpg", "mimeType": "image/jpeg", "buffer": photos[0]})
    expect(page.get_by_text("已上传", exact=True)).to_be_visible()
    confirm = preview(1)
    assert counts(factory) == (1, 1, 1)
    write(confirm, (2, 2, 1))
    reset()

    failed_upload = f"{base}/api/media"
    upload_problem = "数据库暂时无法访问，请稍后重试；若仍失败，请检查数据库和就绪探针。"
    failed_upload_ids = []

    def fail_first_upload(route):
        request_id = route.request.headers["x-request-id"]
        failed_upload_ids.append(request_id)
        route.fulfill(
            status=503,
            headers={"X-Request-ID": request_id},
            json={"detail": upload_problem, "category": "db", "status": "db_unavailable"},
        )

    page.route(failed_upload, fail_first_upload, times=1)
    upload.set_input_files({"name": "reassigned.jpg", "mimeType": "image/jpeg", "buffer": photos[1]})
    expect(page.get_by_text(f"失败：{upload_problem}", exact=False)).to_be_visible()
    expect(page.get_by_text(f"请求 ID {failed_upload_ids[0]}", exact=False)).to_be_visible()
    visual_spec(page, issues, "记一笔/上传失败")
    note.fill("在混合公园看见灰喜鹊")
    confirm = preview(1)
    assert counts(factory) == (2, 2, 1)
    button(page, "重试").click()
    expect(page.get_by_text("已上传", exact=True)).to_be_visible()
    expect(confirm).to_be_disabled()
    assert counts(factory) == (2, 2, 2)
    confirm = preview(2)
    cormorant = page.locator(".draft-card").filter(has=page.get_by_role("heading", name=CORMORANT[0]))
    cormorant.get_by_label("地点").fill("改派公园")
    cormorant.get_by_label("数量").fill("5")
    expect(page.get_by_label("照片归属")).to_have_value("draft-1")
    page.get_by_label("照片归属").select_option("draft-2")
    expect(cormorant.get_by_text("关联照片 · 1", exact=True)).to_be_visible()
    layout(page, "记一笔/混合预览", page.get_by_label("照片归属"), cormorant.get_by_label("地点"), confirm)
    visual_spec(page, issues, "记一笔/混合预览",
                long_text=".draft-card__header h3, .photo-tile__body > strong")
    assert counts(factory) == (2, 2, 2)
    assert sum(method == "POST" and path == "/api/observations" for method, path in requests) == 3
    write(confirm, (4, 3, 2))
    reset()

    note.fill("在部分成功公园看见灰喜鹊和家燕")
    confirm = preview(2)
    assert counts(factory) == (4, 3, 2)
    # A draft-level media validation error still exercises real partial writes.
    outside_media_id = str(uuid4())

    def reject_second_draft(route):
        payload = route.request.post_data_json
        payload["observations"][1]["photo_ids"] = [outside_media_id]
        route.continue_(post_data=payload)

    page.route(f"{base}/api/observations", reject_second_draft, times=1)
    write(confirm, (5, 4, 2), title="部分记录已写入")
    expect(page.get_by_text("草稿引用了本批次之外的照片。")).to_be_visible()
    layout(page, "记一笔/部分成功", button(page, "记录下一次观察"))
    visual_spec(page, issues, "记一笔/部分成功")
    reset()

    request_index = len(requests)
    note.fill("最近 2 条记录")
    button(page, "查询最近记录").click()
    expect(page.get_by_role("heading", name="最近记录")).to_be_visible()
    expect(page.locator(".recent-query li")).to_have_count(2)
    expect(page.locator(".recent-query li").first).to_contain_text("部分成功公园")
    expect(page.locator(".recent-query li").last).to_contain_text("改派公园")
    expect(page.get_by_role("button", name="确认写入", exact=False)).to_have_count(0)
    assert requests[request_index:] == [("GET", "/api/observations?limit=2")]
    assert counts(factory) == (5, 4, 2)


def manage(page, base, factory, photos, requests, mobile, issues):
    page.get_by_role("link", name="观察记录", exact=True).click()
    expect(page).to_have_url(f"{base}/observations")
    place_filter = page.get_by_role("form", name="筛选观察记录").get_by_label("地点")
    filter_button = button(page, "筛选")
    place_filter.fill("改派公园")
    layout(page, "观察记录/筛选", place_filter, filter_button)
    if mobile:
        filter_button.tap()
    else:
        filter_button.click()
    row = page.get_by_role("button", name="普通鸬鹚", exact=False)
    expect(page.locator(".observation-row")).to_have_count(1)
    expect(row).to_be_enabled()
    layout(page, "观察记录/列表", row)
    visual_spec(page, issues, "观察记录/列表", grid=".records-grid",
                long_text=".observation-row__main > strong, .observation-row__main > span:last-child")
    responsive_edges(page, issues, ".records-grid")

    if mobile:
        row.press("Enter")
        close = button(page, "关闭记录详情")
        focus(close)
        expect(button(page, "删除记录")).to_be_visible()
        page.keyboard.press("Shift+Tab")
        focus(button(page, "删除记录"))
        page.keyboard.press("Tab")
        focus(close)
        page.keyboard.press("Escape")
        expect(close).to_have_count(0)
        focus(row)
        row.tap()
        close.tap()
        expect(close).to_have_count(0)
        row.tap()

    detail = page.get_by_role("dialog" if mobile else "complementary", name="记录详情")
    expect(detail.get_by_role("heading", name=CORMORANT[0])).to_be_visible()
    expect(detail.get_by_text("在混合公园看见灰喜鹊", exact=True)).to_be_visible()
    expect(detail.get_by_text("5 只", exact=True)).to_be_visible()
    expect(detail.get_by_text("批次状态：completed")).to_be_visible()
    image_link = detail.get_by_role("link", name="查看原图：reassigned.jpg")
    edit, delete = button(detail, "编辑记录"), button(detail, "删除记录")
    layout(page, "观察记录/详情", image_link, edit, delete)
    visual_spec(page, issues, "观察记录/详情",
                long_text=".observation-detail__title h3, .detail-facts dd, .detail-note p, "
                          ".detail-session p, .detail-photo-grid figcaption")
    image_url = image_link.get_attribute("href")
    assert page.request.get(f"{base}{image_url}").body() == photos[1]
    with page.expect_popup() as original:
        image_link.click()
    original.value.wait_for_load_state()
    expect(original.value).to_have_url(f"{base}{image_url}")
    original.value.close()

    edit.press("Enter")
    edit_dialog = page.get_by_role("dialog", name="编辑观察记录")
    focus(edit_dialog.get_by_label("地点"))
    close_edit = button(edit_dialog, "关闭编辑")
    save = button(edit_dialog, "保存修改")
    close_edit.press("Shift+Tab")
    focus(save)
    page.keyboard.press("Tab")
    focus(close_edit)
    page.keyboard.press("Escape")
    expect(edit_dialog).to_have_count(0)
    focus(edit)

    if mobile:
        edit.tap()
    else:
        edit.click()
    selected = page.request.get(f"{base}/api/observations", params={"place": "改派公园"}).json()["items"][0]
    detail_url = f"{base}/api/observations/{selected['observation_id']}"
    external_detail = page.request.get(detail_url).json()
    updated = page.request.patch(detail_url, data={"version": external_detail["version"], "behavior": "另一窗口更新"})
    assert updated.status == 200
    save.click()
    expect(edit_dialog.get_by_text("记录已更新，请刷新")).to_be_visible()
    expect(save).to_be_disabled()
    layout(page, "观察记录/编辑冲突", button(edit_dialog, "刷新记录"))
    visual_spec(page, issues, "观察记录/编辑冲突")
    button(edit_dialog, "刷新记录").click()
    expect(edit_dialog).to_have_count(0)
    expect(detail.get_by_text("另一窗口更新", exact=True)).to_be_visible()
    edit.click()
    expect(edit_dialog.get_by_label("行为")).to_have_value("另一窗口更新")
    edit_dialog.get_by_label("物种").fill("山喜鹊")
    edit_dialog.get_by_role("option", name="灰喜鹊", exact=False).click()
    layout(page, "观察记录/编辑", close_edit, save)
    visual_spec(page, issues, "观察记录/编辑")
    save.click()
    expect(edit_dialog).to_have_count(0)
    expect(detail.get_by_role("heading", name=GREY[0])).to_be_visible()

    delete.press("Enter")
    confirm = page.get_by_role("alertdialog")
    cancel = button(confirm, "取消")
    destroy = button(confirm, "确认删除这条记录")
    focus(cancel)
    page.keyboard.press("Shift+Tab")
    focus(destroy)
    page.keyboard.press("Tab")
    focus(cancel)
    layout(page, "观察记录/删除确认", cancel, destroy)
    visual_spec(page, issues, "观察记录/删除确认", long_text="#confirm-description")
    expect(confirm.get_by_text("将删除“灰喜鹊”", exact=False)).to_be_visible()
    assert counts(factory) == (5, 4, 2)
    assert all(method != "DELETE" for method, _ in requests)
    page.keyboard.press("Escape")
    expect(confirm).to_have_count(0)
    focus(delete)

    if mobile:
        delete.tap()
    else:
        delete.click()
    destroy.click()
    expect(page.get_by_text("记录已删除", exact=False)).to_be_visible()
    expect(page.get_by_text("没有符合筛选条件的记录")).to_be_visible()
    expect(page.get_by_role("heading", name="观察记录", exact=True)).to_be_focused()
    assert counts(factory) == (4, 4, 2)
    assert sum(method == "DELETE" for method, _ in requests) == 1
    assert sum(method == "PATCH" for method, _ in requests) == 2
    assert page.request.get(f"{base}{image_url}").body() == photos[1]
    with factory() as session:
        media = session.scalar(select(PhotoRow).where(PhotoRow.original_filename == "reassigned.jpg"))
        assert media.observation_id is None and media.session_id
        batch = session.get(SessionRow, media.session_id)
        assert batch.raw_text == "在混合公园看见灰喜鹊" and batch.status == "completed"
        remaining = session.scalar(select(ObservationRow).where(
            ObservationRow.session_id == media.session_id,
        ))
        assert remaining.species == GREY[0] and remaining.place == "混合公园"


def run_width(browser, width, global_schemas):
    issues = []
    with TemporaryDirectory(prefix="vibirding-frontend-") as scratch:
        root = Path(scratch)
        media_dir = root / "media"
        with temporary_schema(SCHEMA_PREFIX) as factory:
            taxonomy = TaxonomyService(factory)
            taxonomy.import_entries([
                SpeciesCatalogEntry(
                    taxonomy_source="ebird", taxonomy_key=key, canonical_chinese_name=name,
                    scientific_name=scientific, aliases=["山喜鹊"] if name == GREY[0] else [],
                )
                for name, scientific, key in (GREY, CORMORANT, SWALLOW)
            ])
            photos = (jpeg("green"), jpeg("blue"))
            model = MockClient([
                split("文本公园", GREY), split("混合公园", GREY),
                split("混合公园", GREY, CORMORANT),
                split("部分成功公园", GREY, SWALLOW),
            ])
            recognizer = FixedBirdIdentifier({photos[0]: CORMORANT, photos[1]: GREY})
            parse_service = ParsePreviewService(
                session_factory=factory, text_splitter=TextSplitService(model),
                photo_preprocessor=PhotoPreprocessService(recognizer),
                assembly=ParseAssemblyService(DryRunMatchingService(taxonomy)),
                media_paths=MediaPaths(media_dir),
            )
            app = create_app(session_factory=factory, media_dir=media_dir, parse_service=parse_service)
            with serve(app, root / "vite.log") as base:
                mobile = width <= 560
                context = browser.new_context(viewport={"width": width, "height": 900}, has_touch=mobile)
                requests = []
                errors = []
                try:
                    context.route("**/*", lambda route: (
                        route.continue_() if route.request.url.startswith(f"{base}/") else route.abort()
                    ))
                    page = context.new_page()
                    page.on("pageerror", lambda error: errors.append(str(error)))

                    def remember(request):
                        if request.url.startswith(f"{base}/api/"):
                            requests.append((request.method, request.url.removeprefix(base)))

                    page.on("request", remember)
                    project_help(page, base, mobile, issues)
                    print(f"[PASS] {width}px 鸟形品牌、五页导航、帮助内容及弹层焦点")
                    capture(page, base, factory, photos, requests, issues)
                    print(f"[PASS] {width}px 记一笔：键盘焦点、布局、输入与只读查询、确认重试及部分成功")
                    manage(page, base, factory, photos, requests, mobile, issues)
                    assert not errors, errors
                    print(f"[PASS] {width}px 观察记录：筛选、原图、编辑冲突、删除、弹层焦点及布局"
                          + ("、触控详情" if mobile else ""))
                finally:
                    context.close()
    assert not root.exists(), "Temporary media/work directory remains"
    assert acceptance_schemas() == global_schemas, "Temporary PostgreSQL schema remains"
    print(f"[PASS] {width}px 清理：Chromium context、Vite、Uvicorn、媒体目录和 schema")
    for issue in dict.fromkeys(issues):
        print(f"[FAIL] {width}px {issue}")
    if not issues:
        print(f"[PASS] {width}px 视觉规格：字号、目标尺寸、对齐和布局、长文本、细线选中及设计 token")
    return len(issues)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="Path to a local Chromium binary")
    args = parser.parse_args()
    schemas = acceptance_schemas()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chromium)
        try:
            failures = sum(run_width(browser, width, schemas) for width in BROWSER_WIDTHS)
        finally:
            browser.close()
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
