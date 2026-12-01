#!/usr/bin/env python3
"""Exercise B3 against real loopback Uvicorn, PostgreSQL, Vite, and Chromium."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx
from openai import APITimeoutError
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine, inspect, text

HEADER = "X-Request-ID"
FAKE_KEY = "B3_SYNTHETIC_CREDENTIAL_90A942"
NOTE = "B3_PRIVATE_NOTE_27B481 看见三只灰喜鹊"
PLACE = "B3_PRIVATE_PLACE_598C7B"
FILENAME = "B3_PRIVATE_FILENAME_C53513.jpg"
BAD_REVISION = "B3_PRIVATE_REVISION_382A"
BAD_HEADER = "B3_PRIVATE_HEADER_D1022"
MODEL_TEXT = "B3_PRIVATE_MODEL_OUTPUT_E350"
IDENTIFIER_TEXT = "B3_PRIVATE_RECOGNITION_OUTPUT_1931"
TABLES = ("observations", "sessions", "photos", "species", "outings", "outing_memos")


def jpeg(color: str) -> bytes:
    with io.BytesIO() as output:
        Image.new("RGB", (24, 16), color).save(output, "JPEG")
        return output.getvalue()


GOOD_PHOTO = jpeg("orange")
BAD_PHOTO = jpeg("blue")
GOOD_HASH = hashlib.sha256(GOOD_PHOTO).hexdigest()
BAD_HASH = hashlib.sha256(BAD_PHOTO).hexdigest()
SENTINELS = (
    FAKE_KEY, NOTE.split()[0], PLACE, FILENAME, GOOD_HASH, BAD_HASH, BAD_REVISION,
    BAD_HEADER, MODEL_TEXT, IDENTIFIER_TEXT,
)


def fake_completion(**request):
    assert os.environ["DEEPSEEK_API_KEY"] == FAKE_KEY
    note = request["messages"][-1]["content"]
    for name in ("openai._base_client", "httpx", "httpcore", "sqlalchemy.engine", "psycopg"):
        logging.getLogger(name).warning("%s %s", FAKE_KEY, note)
    if "test-model-timeout" in note:
        timeout = APITimeoutError(request=httpx.Request("POST", "http://127.0.0.1/"))
        timeout.args = (FAKE_KEY + MODEL_TEXT,)
        raise timeout
    if "test-model-bad-sdk" in note:
        return NS(choices=[], usage=None)
    if "test-model-structure" in note:
        return NS(choices=[NS(message=NS(
            content=None,
            tool_calls=[NS(id="stub", function=NS(name=MODEL_TEXT, arguments="{}"))],
        ))], usage=None)
    arguments = {
        "shared_context": {"place": PLACE, "obs_date": "2026-11-29"},
        "observations": [{"species_label": "灰喜鹊", "count": 3, "raw_note": NOTE}],
    }
    return NS(choices=[NS(message=NS(
        content=None,
        tool_calls=[NS(id="stub", function=NS(name="return_text_split", arguments=json.dumps(arguments)))],
    ))], usage=None)


def fixture_app():
    """Uvicorn calls the production factory with only provider I/O replaced."""
    from vibirding import config
    from vibirding.api.deployment import create_service_app
    from vibirding.llm.deepseek_client import DeepSeekError
    from vibirding.services.observations import ObservationReadService
    from vibirding.tools.bird_id import _HhoError

    config.MEDIA_DIR = Path(os.environ["B3_MEDIA_DIR"])
    original_list = ObservationReadService.list_observations

    def list_observations(self, query):
        if query.filters.place == "test-web-error":
            raise RuntimeError(FAKE_KEY + MODEL_TEXT)
        return original_list(self, query)

    def openai_stub(**kwargs):
        assert kwargs["api_key"] == FAKE_KEY
        if os.environ.get("B3_FAIL_MODEL_INIT"):
            raise DeepSeekError(FAKE_KEY + MODEL_TEXT)
        return NS(chat=NS(completions=NS(create=fake_completion)))

    def fake_upload(image_path, key):
        assert key == FAKE_KEY
        if Path(image_path).stem == BAD_HASH and not Path(os.environ["B3_RECOGNITION_RECOVERED"]).exists():
            raise _HhoError(FAKE_KEY + IDENTIFIER_TEXT + image_path)
        return "local-fixture-result"

    def fake_poll(result_id, key):
        assert result_id == "local-fixture-result" and key == FAKE_KEY
        if Path(os.environ["B3_NO_CANDIDATE"]).exists():
            return []
        return [{"list": [[98, "灰喜鹊|Azure-winged Magpie|Cyanopica cyanus"]]}]

    def unexpected_http(*_args, **_kwargs):
        Path(os.environ["B3_UNEXPECTED_HTTP"]).touch()
        raise AssertionError("Unexpected outbound provider HTTP")

    patch("vibirding.llm.deepseek_client.OpenAI", openai_stub).start()
    patch("vibirding.tools.bird_id._upload", fake_upload).start()
    patch("vibirding.tools.bird_id._poll", fake_poll).start()
    patch("vibirding.services.observations.ObservationReadService.list_observations", list_observations).start()
    patch("httpx.Client.send", unexpected_http).start()
    return create_service_app()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def valid_id(value: str | None) -> bool:
    if value is None:
        return False
    try:
        parsed = UUID(value)
    except ValueError:
        return False
    return str(parsed) == value and parsed.version == 4


def stop_process(process: subprocess.Popen) -> None:
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)


def exercise(pg_bin: Path, output: Path, cluster: Path) -> None:
    cluster.chmod(0o755)
    db_dir = cluster / "data"
    db_dir.mkdir()
    run_as = []
    if os.geteuid() == 0:
        subprocess.run(["chown", "nobody:nogroup", db_dir], check=True)
        run_as = ["runuser", "-u", "nobody", "--"]

    pg_port, app_port, proxy_port = (free_port() for _ in range(3))
    assert len({pg_port, app_port, proxy_port}) == 3
    pg_server_log = db_dir / "server.log"
    db_url = f"postgresql+psycopg://b3:{FAKE_KEY}@127.0.0.1:{pg_port}/postgres"
    app_url = f"http://127.0.0.1:{app_port}"
    proxy_url = f"http://127.0.0.1:{proxy_port}"

    env = {
        **os.environ,
        "DATABASE_URL": db_url,
        "DEEPSEEK_API_KEY": FAKE_KEY,
        "HHO_API_KEY": FAKE_KEY,
        "EBIRD_API_KEY": FAKE_KEY,
        "GEMINI_API_KEY": FAKE_KEY,
        "OPENAI_LOG": "debug",
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
        "PYTHON_DOTENV_DISABLED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join((str(ROOT / "scripts"), str(ROOT))),
        "B3_MEDIA_DIR": str(cluster / "media"),
        "B3_NO_CANDIDATE": str(cluster / "no-candidate"),
        "B3_RECOGNITION_RECOVERED": str(cluster / "recognition-recovered"),
        "B3_UNEXPECTED_HTTP": str(output / "unexpected-outbound-http"),
        "VIBIRDING_BUILD_SHA": FAKE_KEY,
    }
    passed = 0
    evidence = output / "diagnostic-responses.jsonl"

    def check(label: str, condition: bool) -> None:
        nonlocal passed
        assert condition, label
        passed += 1
        print(f"[PASS] {label}", flush=True)

    def save_diagnostic(response: httpx.Response) -> None:
        with evidence.open("a", encoding="utf-8") as stream:
            print(json.dumps({
                "status": response.status_code,
                "headers": dict(response.headers),
                "body": response.text,
            }, ensure_ascii=False), file=stream)

    def pg(command: str) -> None:
        args = {
            "start": ["-l", str(pg_server_log), "-o", f"-h 127.0.0.1 -p {pg_port} -k '' -c jit=off"],
            "stop": ["-m", "fast"],
        }[command]
        with (output / "pg-control.log").open("ab") as stream:
            subprocess.run(
                [*run_as, str(pg_bin / "pg_ctl"), "-D", str(db_dir), "-w", *args, command],
                check=True, stdout=stream, stderr=subprocess.STDOUT, timeout=20,
            )

    @contextmanager
    def process(label: str, command: list[str], **overrides: str):
        with (output / f"{label}.log").open("wb") as stream:
            proc = subprocess.Popen(
                command, cwd=ROOT, env={**env, **overrides}, stdout=stream,
                stderr=subprocess.STDOUT, start_new_session=True,
            )
            try:
                yield proc
            finally:
                stop_process(proc)

    @contextmanager
    def server(label: str, **overrides: str):
        with process(label, [
            sys.executable, "-m", "uvicorn", "check_v3_b3_diagnostics:fixture_app",
            "--factory", "--host", "127.0.0.1", "--port", str(app_port), "--log-level", "trace",
        ], **overrides) as proc:
            yield proc

    def wait_http(proc, url: str) -> httpx.Response:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                return httpx.get(url, timeout=1, trust_env=False)
            except httpx.TransportError:
                time.sleep(0.1)
        raise AssertionError("Service failed to listen; see process logs")

    def error(response: httpx.Response, code: int, category: str, status: str, action: str) -> str:
        save_diagnostic(response)
        payload = response.json()
        assert (response.status_code, payload["category"], payload["status"]) == (code, category, status)
        assert isinstance(payload["detail"], str) and action in payload["detail"]
        assert set(payload) == {"detail", "category", "status"}
        request_id = response.headers.get(HEADER)
        assert valid_id(request_id)
        return request_id

    def stage(label: str, stage_name: str, category: str, outcome: str, request_id: str = "") -> bool:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            log = (output / f"{label}.log").read_text()
            if any(
                f"stage={stage_name} category={category} status={outcome} " in line
                and (not request_id or f"request_id={request_id}" in line)
                for line in log.splitlines()
            ):
                return True
            time.sleep(0.02)
        return False

    with (output / "pg-control.log").open("wb") as stream:
        subprocess.run([
            *run_as, str(pg_bin / "initdb"), "-D", str(db_dir), "-U", "b3",
            "-A", "trust", "--no-locale", "--encoding=UTF8",
        ], check=True, stdout=stream, stderr=subprocess.STDOUT, timeout=30)

    pg("start")
    engine = create_engine(db_url, pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            check("B1 PostgreSQL starts with an empty schema", inspect(connection).get_table_names() == [])
        with (
            sync_playwright() as playwright,
            httpx.Client(base_url=app_url, trust_env=False, timeout=10) as client,
        ):
            browser = playwright.chromium.launch()
            page = browser.new_page()
            page.route("**/*", lambda route: (
                route.continue_() if route.request.url.startswith(f"{app_url}/") else route.abort()
            ))
            with server("app") as app:
                ready = wait_http(app, f"{app_url}/readyz")
                save_diagnostic(ready)
                check("B1 empty DB reaches head 0006 and ignores malformed build ID", ready.status_code == 200
                      and ready.json() == {
                          "status": "ready", "db_revisions": ["0006"], "expected_revision": "0006",
                          "build_type": "development", "build_sha": None,
                      })
                health = client.get("/healthz")
                save_diagnostic(health)
                check("B1 health 200 and probes uncached with IDs", health.json() == {"status": "alive"}
                      and all(r.headers["Cache-Control"] == "no-store" and valid_id(r.headers.get(HEADER))
                              for r in (health, ready)))
                with engine.begin() as connection:
                    check("B1 startup creates six business tables and Alembic table",
                          set(inspect(connection).get_table_names()) == {*TABLES, "alembic_version"})
                    connection.execute(text(
                        "INSERT INTO species (id, taxonomy_source, taxonomy_key, "
                        "canonical_chinese_name, scientific_name) "
                        "VALUES (:id, 'fixture', 'azwmag1', '灰喜鹊', 'Cyanopica cyanus')"
                    ), {"id": uuid4()})

                home, records, life_list, outings = (client.get(path) for path in (
                    "/", "/observations", "/life-list", f"/outings?outing_id={uuid4()}",
                ))
                asset = re.search(r'src="(/assets/[^"]+\.js)"', home.text)
                check("B1 four pages and production JavaScript are same-origin",
                      home.status_code == records.status_code == life_list.status_code == outings.status_code == 200
                      and home.content == records.content == life_list.content == outings.content
                      and asset is not None and client.get(asset[1]).status_code == 200)
                good = client.post("/api/media", files={"photo": (FILENAME, GOOD_PHOTO, "image/jpeg")})
                bad = client.post("/api/media", files={"photo": (FILENAME, BAD_PHOTO, "image/jpeg")})
                check("B1 media uploads and raw bytes served same-origin", good.status_code == bad.status_code == 201
                      and good.json()["hash"] == GOOD_HASH and bad.json()["hash"] == BAD_HASH
                      and client.get(good.json()["url"]).content == GOOD_PHOTO)
                media_id = good.json()["media_id"]
                bad_id = bad.json()["media_id"]

                parse_id = str(uuid4())
                preview = client.post(
                    "/api/parse", headers={HEADER: parse_id, "Authorization": f"Bearer {FAKE_KEY}"},
                    json={"text": NOTE, "media_ids": [media_id]},
                )
                drafts = preview.json()["draft_observations"]
                check("caller ID echoed; B1 parse preserves private note, place and photo in business data",
                      preview.headers.get(HEADER) == parse_id and preview.status_code == 200
                      and len(drafts) == 1 and drafts[0]["raw_note"] == NOTE
                      and drafts[0]["place"] == PLACE and drafts[0]["photo_ids"] == [media_id])
                confirmation = {
                    "text": NOTE, "media_ids": [media_id], "observations": drafts,
                    "confirmed": True, "client_token": str(uuid4()),
                }
                written = client.post("/api/observations", json=confirmation)
                confirm_id = written.headers.get(HEADER)
                check("server-generated ID; B1 confirm 201 and one created record",
                      valid_id(confirm_id) and confirm_id != parse_id and written.status_code == 201
                      and len(written.json()["created"]) == 1 and not written.json()["failed"])
                observation_id = written.json()["created"][0]["observation_id"]
                check("parse/model/recognition share the supplied ID and confirm logs its generated ID",
                      stage("app", "parse", "web", "ok", parse_id)
                      and stage("app", "model_init", "model", "ok", parse_id)
                      and stage("app", "recognition", "recognition", "identified", parse_id)
                      and stage("app", "confirm", "web", "ok", confirm_id))
                filtered = client.get("/api/observations", params={"place": PLACE})
                check("sentinel place filter retrieves the confirmed record", filtered.status_code == 200
                      and [row["observation_id"] for row in filtered.json()["items"]] == [observation_id])

                invalid = client.post(
                    "/api/parse", headers={HEADER: BAD_HEADER},
                    json={"text": NOTE, "media_ids": [GOOD_HASH], FAKE_KEY: PLACE},
                )
                invalid_id = error(invalid, 422, "web", "rejected", "检查输入")
                duplicate_id = str(uuid4())
                duplicate = client.get("/healthz", headers=[(HEADER, duplicate_id), (HEADER, duplicate_id)])
                save_diagnostic(duplicate)
                check("invalid and duplicate client IDs are replaced, including on errors",
                      invalid_id != BAD_HEADER and valid_id(duplicate.headers.get(HEADER))
                      and duplicate.headers[HEADER] != duplicate_id)
                malformed = client.post(
                    "/api/media",
                    headers={"Content-Type": f"multipart/form-data; unexpected={FAKE_KEY}"},
                    content=NOTE.encode(),
                )
                check("malformed multipart uses a safe Web 400",
                      error(malformed, 400, "web", "rejected", "检查输入") is not None)
                missing = client.get(f"/media/{GOOD_HASH}.missing", params={"place": PLACE})
                check("missing media path returns a safe Web 404",
                      error(missing, 404, "web", "rejected", "检查地址") is not None)
                web_failure = client.get("/api/observations", params={"place": "test-web-error", "species": FAKE_KEY})
                web_id = error(web_failure, 500, "web", "failed", "重试")
                check("unexpected Web exception is classified without traceback", stage("app", "api", "web", "failed", web_id))

                for trigger, phase, action in (
                    ("test-model-timeout", "model_request", "稍后重试"),
                    ("test-model-structure", "model_structure", "重试整理"),
                    ("test-model-bad-sdk", "model_structure", "格式无效"),
                ):
                    supplied = str(uuid4())
                    response = client.post("/api/parse", headers={HEADER: supplied},
                                           json={"text": f"{trigger} {NOTE}", "media_ids": []})
                    model_id = error(response, 502, "model", "failed", action)
                    check(f"T-22 {trigger}: 502, safe recovery and correlated {phase}",
                          model_id == supplied and stage("app", phase, "model", "failed", model_id)
                          and stage("app", "parse", "model", "failed", model_id))

                partial = client.post("/api/parse", json={"text": NOTE, "media_ids": [bad_id, media_id]})
                partial_payload = partial.json()
                with evidence.open("a", encoding="utf-8") as stream:
                    print(json.dumps(partial_payload["warnings"], ensure_ascii=False), file=stream)
                check("T-22 single photo failure preserves the other draft and logs recognition failure",
                      partial.status_code == 200 and partial_payload["draft_observations"][0]["photo_ids"] == [media_id]
                      and any("照片识别失败" in warning and "稍后重试" in warning for warning in partial_payload["warnings"])
                      and stage("app", "recognition", "recognition", "failed", partial.headers[HEADER])
                      and stage("app", "parse", "web", "ok", partial.headers[HEADER]))

                no_candidate = Path(env["B3_NO_CANDIDATE"])
                no_candidate.touch()
                try:
                    no_bird = client.post("/api/parse", json={"text": "", "media_ids": [media_id]})
                finally:
                    no_candidate.unlink()
                save_diagnostic(no_bird)
                check("normal no-candidate outcome preserves the existing 200 warning",
                      no_bird.status_code == 200 and no_bird.json()["draft_observations"] == []
                      and no_bird.json()["warnings"] == [
                          f"照片 {media_id}：懂鸟检测到目标但没有给出候选种。",
                      ]
                      and stage("app", "recognition", "recognition", "unrecognized", no_bird.headers[HEADER]))

                page.goto(app_url)
                note_editor = page.get_by_role("textbox", name="观察笔记")
                for trigger, action in (
                    ("test-model-timeout", "文字整理模型请求失败，请稍后重试。"),
                    ("test-model-structure", "文字整理模型返回的格式无效，请重试整理"),
                ):
                    note_editor.fill(f"{trigger} {NOTE}")
                    with page.expect_response(lambda r: r.url.endswith("/api/parse")) as browser_error:
                        page.get_by_role("button", name="整理观察笔记").click()
                    result = browser_error.value
                    save_diagnostic(httpx.Response(result.status, headers=result.headers, content=result.body()))
                    browser_model_id = result.header_value(HEADER)
                    expect(page.get_by_role("alert")).to_contain_text(action)
                    expect(page.get_by_role("alert")).to_contain_text(f"请求 ID {browser_model_id}")
                    check(f"T-22 Chromium model feedback and correlated recovery for {trigger}",
                          result.status == 502 and valid_id(browser_model_id))
                note_editor.fill("")
                with page.expect_response(lambda r: r.url.endswith("/api/media")):
                    page.locator('input[type="file"]').set_input_files(
                        {"name": FILENAME, "mimeType": "image/jpeg", "buffer": BAD_PHOTO}
                    )
                with page.expect_response(lambda r: r.url.endswith("/api/parse")) as photo_response:
                    page.get_by_role("button", name="整理观察笔记").click()
                expect(page.get_by_text("第 1 张照片：照片识别失败", exact=False)).to_be_visible()
                expect(page.get_by_text("本次没有生成可确认的草稿。", exact=False)).to_be_visible()
                photo_request_id = photo_response.value.header_value(HEADER)
                save_diagnostic(httpx.Response(
                    photo_response.value.status, headers=photo_response.value.headers,
                    content=photo_response.value.body(),
                ))
                check("T-22 Chromium visibly shows failed photo and recovery with zero drafts",
                      photo_response.value.status == 200 and valid_id(photo_request_id)
                      and stage("app", "recognition", "recognition", "failed", photo_request_id))
                Path(env["B3_RECOGNITION_RECOVERED"]).touch()
                with page.expect_response(lambda r: r.url.endswith("/api/parse")) as retry_photo:
                    page.get_by_role("button", name="整理观察笔记").click()
                expect(page.get_by_role("button", name="确认写入 1 条")).to_be_enabled()
                retry_photo_id = retry_photo.value.header_value(HEADER)
                check("T-22 Chromium retries the same photo after recognition recovers",
                      retry_photo.value.status == 200 and valid_id(retry_photo_id)
                      and retry_photo_id != photo_request_id
                      and stage("app", "recognition", "recognition", "identified", retry_photo_id))

                pg("stop")
                try:
                    health = client.get("/healthz")
                    ready = client.get("/readyz")
                    for probe in (health, ready):
                        save_diagnostic(probe)
                    check("T-22 stopped PostgreSQL leaves health alive and readiness DB-unavailable",
                          health.status_code == 200 and health.json()["status"] == "alive"
                          and ready.status_code == 503 and ready.json()["status"] == "db_unavailable"
                          and stage("app", "readyz", "db", "db_unavailable", ready.headers[HEADER]))
                    down_read = client.get("/api/observations", params={"place": PLACE})
                    db_id = error(down_read, 503, "db", "db_unavailable", "就绪探针")
                    down_write = client.post("/api/observations", json=confirmation)
                    db_write_id = error(down_write, 503, "db", "db_unavailable", "稍后重试")
                    check("T-22 stopped DB classifies both HTTP read and confirm and echoes IDs",
                          stage("app", "api", "db", "db_unavailable", db_id)
                          and stage("app", "confirm", "db", "db_unavailable", db_write_id))
                    with page.expect_response(lambda r: "/api/observations?" in r.url) as browser_db_error:
                        page.goto(f"{app_url}/observations")
                    result = browser_db_error.value
                    save_diagnostic(httpx.Response(result.status, headers=result.headers, content=result.body()))
                    expect(page.get_by_text("数据库暂时无法访问", exact=False)).to_be_visible()
                    check("T-22 Chromium offers a list retry during DB outage",
                          page.get_by_role("button", name="重试列表").is_visible())
                    with server("db-startup-failed") as failed:
                        check("B1 startup with stopped DB fails safely",
                              failed.wait(timeout=10) != 0 and stage("db-startup-failed", "startup", "db", "db_unavailable"))
                finally:
                    pg("start")

                page.get_by_role("button", name="重试列表").click()
                expect(page.get_by_text("灰喜鹊", exact=True).first).to_be_visible()
                restored = client.post("/api/observations", json=confirmation)
                check("T-22 PostgreSQL restart allows idempotent confirm and Chromium retry",
                      restored.status_code == 201 and restored.json() == written.json())

                with engine.begin() as connection:
                    connection.execute(text("UPDATE alembic_version SET version_num = :revision"),
                                       {"revision": BAD_REVISION})
                drift = client.get("/readyz")
                save_diagnostic(drift)
                check("B1 readiness reports unknown migration revision safely", drift.status_code == 503
                      and drift.json()["status"] == "migration_not_at_head" and drift.json()["db_revisions"] is None
                      and stage("app", "readyz", "db", "migration_not_at_head", drift.headers[HEADER]))

            with server("migration-startup-failed") as failed:
                check("B1 invalid revision fails startup as migration_failed",
                      failed.wait(timeout=10) != 0 and stage("migration-startup-failed", "startup", "db", "migration_failed"))
            with engine.begin() as connection:
                connection.execute(text("UPDATE alembic_version SET version_num = '0006'"))

            expect(page.get_by_role("button", name="筛选", exact=True)).to_be_visible()
            page.get_by_role("button", name="筛选", exact=True).click()
            list_alert = page.get_by_role("alert").filter(has=page.get_by_text("记录列表读取失败", exact=True))
            offline = list_alert.get_by_text("无法连接 Web 服务", exact=False)
            expect(offline).to_be_visible()
            offline_id = re.search(r"请求 ID ([0-9a-f-]+)", offline.inner_text())
            check("T-22 stopped backend gives Web recovery plus browser-generated ID",
                  offline_id is not None and valid_id(offline_id[1]) and app.poll() is not None
                  and offline_id[1] not in (output / "app.log").read_text())

            with process("vite", [
                "npm", "--prefix", "frontend", "run", "dev", "--", "--port", str(proxy_port),
            ], VITE_API_TARGET=app_url) as vite:
                assert wait_http(vite, proxy_url).status_code == 200
                proxy_id = str(uuid4())
                proxy_failure = client.get(f"{proxy_url}/api/observations", params={"place": PLACE},
                                           headers={HEADER: proxy_id})
                save_diagnostic(proxy_failure)
                check("T-22 stopped upstream: Vite emits only correlated Web failure for 502",
                      proxy_failure.status_code == 502 and proxy_failure.headers.get(HEADER) == proxy_id
                      and stage("vite", "proxy", "web", "failed", proxy_id))

            isolated_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
            with server("app-restored", VIBIRDING_BUILD_SHA=isolated_sha, B3_FAIL_MODEL_INIT="1") as restored_app:
                ready = wait_http(restored_app, f"{app_url}/readyz")
                save_diagnostic(ready)
                check("B1 backend restart returns ready and valid build SHA",
                      ready.status_code == 200 and ready.json()["build_type"] == "release"
                      and ready.json()["build_sha"] == isolated_sha)
                page.get_by_role("button", name="重试列表").click()
                expect(page.get_by_text("灰喜鹊", exact=True).first).to_be_visible()
                detail = client.get(f"/api/observations/{observation_id}")
                check("T-22 Web recovers and B1 data and media survive backend and DB restarts",
                      detail.status_code == 200 and detail.json()["session"]["raw_text"] == NOTE
                      and client.get(good.json()["url"]).content == GOOD_PHOTO)
                photo_only = client.post("/api/parse", json={"text": "", "media_ids": [media_id]})
                check("photo-only parse works before any DeepSeek initialization",
                      photo_only.status_code == 200 and len(photo_only.json()["draft_observations"]) == 1
                      and not (output / "app-restored.log").read_text().count("stage=model_init"))
                init_error = client.post("/api/parse", json={"text": NOTE, "media_ids": []})
                init_id = error(init_error, 502, "model", "failed", "检查模型服务配置")
                check("model construction failure is isolated and correlated",
                      stage("app-restored", "model_init", "model", "failed", init_id))
                with engine.connect() as connection:
                    counts = [connection.scalar(text(f"SELECT count(*) FROM {table}")) for table in TABLES]
                check("B1 final persisted counts: 1 observation, 1 session, 2 photos, 1 species",
                      counts == [1, 1, 2, 1, 0, 0])
            browser.close()
    finally:
        engine.dispose()
        pg("stop")
        (output / "postgres.log").write_bytes(pg_server_log.read_bytes())

    check("provider outbound HTTP attempts: 0", not (output / "unexpected-outbound-http").exists())
    field_pattern = re.compile(
        r"(INFO|WARNING): +stage=[a-z_0-9]+ category=(web|db|model|recognition) status=[a-z_]+ "
        r"elapsed_ms=\d+( request_id=[a-f0-9-]{36})?( http_status=\d{3})?"
    )
    app_logs = sorted(output.glob("app*.log")) + sorted(output.glob("*startup-failed.log"))
    check("all application log lines match the diagnostic field allowlist",
          all(field_pattern.fullmatch(line) for path in app_logs for line in path.read_text().splitlines()))
    paths = sorted([*output.glob("*.log"), evidence])
    hits = [(path.name, i) for path in paths for i, s in enumerate(SENTINELS) if s.encode() in path.read_bytes()]
    check(f"sentinel scan: {len(SENTINELS)} sentinels, {len(paths)} files, 0 hits", not hits)
    print("Scanned " + ", ".join(path.name for path in paths))
    print(f"{passed}/{passed} checks passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, required=True, help="Directory containing PostgreSQL initdb and pg_ctl")
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for diagnostic evidence")
    args = parser.parse_args()
    args.output_dir.mkdir()
    with TemporaryDirectory(prefix="vibirding-b3-fixture-", dir="/var/tmp") as scratch:
        exercise(args.pg_bin.resolve(), args.output_dir.resolve(), Path(scratch))
