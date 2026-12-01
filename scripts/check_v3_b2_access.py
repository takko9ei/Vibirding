#!/usr/bin/env python
"""Exercise the B2 boundary with real HTTP, synthetic devices, and disposable PostgreSQL."""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
import uvicorn
import yaml
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from check_v3_b4_backup import database_state, fixture_database
from vibirding.api.deployment import create_service_app

JPEG = b"\xff\xd8\xff\xe0B2 original fixture\xff\xd9"
PHOTO = ("b2-original.jpg", JPEG, "image/jpeg")
DEVICES = {"Bearer b2-device-a", "Bearer b2-device-b"}
METHODS = ["GET", "HEAD", "POST", "PATCH", "DELETE"]
ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def serve(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", forwarded_allow_ips="127.0.0.1"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started, "Uvicorn did not start"
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            assert not thread.is_alive(), "Uvicorn did not stop"


def fixture_gateway(origin: str) -> Starlette:
    """Substitute the admission decision while forwarding to real loopback Uvicorn."""
    async def forward(request: Request) -> Response:
        if request.headers.get("authorization") not in DEVICES:
            return Response(status_code=403)
        headers = {
            name: value for name, value in request.headers.items()
            if name in {"host", "origin", "sec-fetch-site", "content-type", "range", "if-none-match"}
        }
        headers["x-forwarded-proto"] = "https"
        async with httpx.AsyncClient(base_url=origin, trust_env=False) as client:
            upstream = await client.request(
                request.method, request.url.path, params=request.query_params,
                headers=headers, content=await request.body(),
            )
        headers = {name: value for name, value in upstream.headers.items() if name != "transfer-encoding"}
        return Response(upstream.content, status_code=upstream.status_code, headers=headers)

    return Starlette(routes=[Route("/{path:path}", forward, methods=METHODS)])


def check(description: str, condition: bool) -> None:
    assert condition, description
    print(f"[PASS] {description}", flush=True)


def check_deployment() -> None:
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    check("生产 Compose 无宿主机端口，私有网关共享应用网络命名空间",
          all(not service.get("ports") for service in services.values())
          and services["tailscale"]["network_mode"] == "service:app")
    cmd_line = next(line for line in (ROOT / "Dockerfile").read_text().splitlines() if line.startswith("CMD "))
    cmd = json.loads(cmd_line.removeprefix("CMD "))
    check("容器内 HTTP 与代理信任均仅限 loopback",
          cmd[cmd.index("--host") + 1] == cmd[cmd.index("--forwarded-allow-ips") + 1] == "127.0.0.1")
    gateway = json.loads((ROOT / "deploy/tailscale/serve.json").read_text())
    check("网关仅有私网 HTTPS 整站代理，原图无独立挂载或 Funnel",
          gateway["TCP"] == {"443": {"HTTPS": True}}
          and gateway["Web"] == {"${TS_CERT_DOMAIN}:443": {"Handlers": {
              "/": {"Proxy": "http://127.0.0.1:8000"},
          }}}
          and not gateway["AllowFunnel"]
          and not any("/app/media" in mount for mount in services["tailscale"]["volumes"]))


def confirmed_payload(media_id: str) -> dict:
    return {
        "text": "B2 合成原文", "media_ids": [media_id], "confirmed": True,
        "client_token": str(uuid4()),
        "observations": [{
            "client_draft_id": "b2-draft", "species_label": "灰喜鹊", "count": 3,
            "raw_note": "B2 合成原文", "source": "text", "photo_ids": [media_id],
        }],
    }


def exercise(base: str, media: Path, db_params: dict) -> tuple[str, str]:
    with (
        httpx.Client(base_url=base, headers={"Authorization": "Bearer b2-device-a"}, trust_env=False) as a,
        httpx.Client(base_url=base, headers={"Authorization": "Bearer b2-device-b"}, trust_env=False) as b,
        httpx.Client(base_url=base, headers={"Tailscale-User-Login": "spoofed"}, trust_env=False) as visitor,
    ):
        browser_headers = {"Origin": base.replace("http://", "https://"), "Sec-Fetch-Site": "same-origin"}
        uploaded = a.post("/api/media", files={"photo": PHOTO}, headers=browser_headers)
        check("获准设备 A 同源上传", uploaded.status_code == 201)
        url = uploaded.json()["url"]
        created = a.post("/api/observations", json=confirmed_payload(uploaded.json()["media_id"]), headers=browser_headers)
        check("获准设备 A 同源确认记录", created.status_code == 201 and len(created.json()["created"]) == 1)
        observation_id = created.json()["created"][0]["observation_id"]
        detail_path = f"/api/observations/{observation_id}"
        deep_link = f"/observations?observation_id={observation_id}"
        listed, detail = b.get("/api/observations"), b.get(detail_path)
        check("获准设备 B 读回列表、详情和照片关系",
              listed.json()["items"][0]["observation_id"] == observation_id and detail.json()["photos"][0]["url"] == url)

        page = b.get(deep_link)
        asset = re.search(r'\bsrc="(/assets/[^"]+\.js)"', page.text)
        check("获准设备 B 刷新深链并读取同源构建资源", page.status_code == 200 and asset is not None)
        asset_path = asset.group(1)
        asset_response = b.get(asset_path)
        check("构建资源仍可经同源入口读取", asset_response.status_code == 200)

        photo, head = b.get(url), b.head(url)
        etag = photo.headers["ETag"]
        range_header, conditional = {"Range": "bytes=0-7"}, {"If-None-Match": etag}
        partial, cached = b.get(url, headers=range_header), b.get(url, headers=conditional)
        check("原件 GET/HEAD 字节和元数据", photo.status_code == head.status_code == 200 and
              photo.content == JPEG and head.content == b"" and head.headers["ETag"] == etag)
        check("原件 Range 与条件读取", partial.status_code == 206 and partial.content == JPEG[:8]
              and cached.status_code == 304 and cached.content == b"")
        check("页面、API、构建资源及原件禁止存储和跨源嵌入", all(
            r.headers["Cache-Control"] == "private, no-store"
            and r.headers["Cross-Origin-Resource-Policy"] == "same-origin"
            for r in (page, listed, detail, asset_response, photo, head, partial, cached)
        ))

        for path in ("/", deep_link, "/life-list", "/outings", asset_path, "/api/observations", detail_path,
                     "/api/life-list", "/api/outings", f"/api/outings/{uuid4()}", "/docs", "/openapi.json", "/healthz", "/readyz"):
            check(f"未获准设备无法读取 {path}", visitor.get(path).status_code == 403)
        for method, headers in (("GET", {}), ("HEAD", {}), ("GET", range_header), ("GET", conditional)):
            denied = visitor.request(method, url, headers=headers)
            check(f"未获准设备无法直读原件 {method} {','.join(headers)}",
                  denied.status_code == 403 and denied.content == b"" and "x-request-id" not in denied.headers)

        version = detail.json()["version"]
        second_photo = ("b2-denied.jpg", JPEG.replace(b"original", b"denied"), "image/jpeg")
        idle_upload = a.post("/api/media", files={"photo": ("idle.jpg", JPEG.replace(b"original", b"idle"), "image/jpeg")})
        check("获准的非浏览器客户端仍可写入", idle_upload.status_code == 201)
        idle_id = idle_upload.json()["media_id"]
        before_db = database_state(db_params)
        before = {item.name: item.read_bytes() for item in media.iterdir()}
        for method, path, payload in (
            ("POST", "/api/media", {"files": {"photo": second_photo}}),
            ("POST", "/api/parse", {"json": {"text": "未授权请求", "media_ids": []}}),
            ("POST", "/api/observations", {"json": confirmed_payload(idle_id)}),
            ("POST", "/api/outings", {"json": {"outing_id": str(uuid4()), "title": "未授权经历"}}),
            ("PATCH", detail_path, {"json": {"version": version, "count": 42}}),
            ("DELETE", detail_path, {}),
            ("POST", "/api/life-list/review/confirm", {"json": {
                "species_id": str(uuid4()),
                "observations": [{"observation_id": observation_id, "version": version}],
            }}),
        ):
            response = visitor.request(method, path, **payload)
            check(f"未获准设备无法写入 {method} {path}", response.status_code == 403 and "x-request-id" not in response.headers)

        for headers in ({"Origin": "https://other.invalid"}, {"Origin": "null"},
                        {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "cross-site"}):
            response = a.post("/api/media", files={"photo": second_photo}, headers=headers)
            check(f"获准设备上的跨源写被应用拦截 {headers}", response.status_code == 403
                  and "x-request-id" in response.headers)
        check("拒绝后数据库记录、照片关系及原件目录无变化",
              database_state(db_params) == before_db
              and {item.name: item.read_bytes() for item in media.iterdir()} == before)

        updated = b.patch(detail_path, json={"version": version, "count": 4}, headers=browser_headers)
        check("获准设备 B 编辑、设备 A 读回", updated.status_code == 200 and a.get(detail_path).json()["count"] == 4)
        return detail_path, url


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, type=int, help="Port of disposable loopback PostgreSQL")
    parser.add_argument("--pg-user", default="vibirding")
    args = parser.parse_args()
    check_deployment()
    with fixture_database(args.port, args.pg_user) as (url, db_params), TemporaryDirectory(prefix="vibirding-b2-") as tmp:
        media = Path(tmp) / "media"
        with patch.dict(os.environ, {"DATABASE_URL": url, "VIBIRDING_MEDIA_DIR": str(media)}):
            with serve(create_service_app()) as origin, serve(fixture_gateway(origin)) as gateway:
                detail_path, photo_path = exercise(gateway, media, db_params)
            with serve(create_service_app()) as origin, serve(fixture_gateway(origin)) as gateway:
                with httpx.Client(base_url=gateway, headers={"Authorization": "Bearer b2-device-b"}, trust_env=False) as b:
                    check("服务重启后另一获准设备仍可读回编辑和原图",
                          b.get(detail_path).json()["count"] == 4 and b.get(photo_path).content == JPEG)


if __name__ == "__main__":
    main()
