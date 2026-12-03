#!/usr/bin/env python
"""Run T-20 using two disposable loopback PostgreSQL 16 instances."""

from __future__ import annotations

import argparse
import contextlib
import errno
import io
import json
import os
import pty
import select
import subprocess
import sys
import tarfile
import termios
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from psycopg import sql
from sqlalchemy import select as select_rows

from backup import DUMP, MANIFEST, TABLES, crypt_file
from check_v2_frontend_acceptance import jpeg, serve
from vibirding.api.app import create_app
from vibirding.db.models import DialogueWriteAuditRow, ObservationRow, OutingRow, PhotoRow, SessionRow, SpeciesRow
from vibirding.db.repository import OutingRepository
from vibirding.db.repository import PhotoRepository
from vibirding.db.session import build_engine, build_session_factory
from vibirding.schemas import BirdIdCandidate, BirdIdResult
from vibirding.services.media import MEDIA_MAINTENANCE_LOCK_ID, MediaStorageService, file_fingerprint
from vibirding.tools.bird_id import BirdIdTool

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = f"Synthetic-B4-{uuid4()}"
RAW_TEXT = "合成批次原文：\n早晨在试验公园看到灰喜鹊。"
RAW_NOTE = "两只灰喜鹊\n原始标点、空行保留。\n"
NO_SESSION_NOTE = "旧单条观察\n没有批次。"
SEEN: list[tuple[Path, bytes]] = []
CHECKS: list[str] = []
TRANSCRIPTS: list[bytes] = []


def check(description, condition):
    assert condition, description
    CHECKS.append(description)
    print(f"[PASS] {description}", flush=True)


@contextlib.contextmanager
def fixture_database(port, username, *, migrate=False):
    name = f"vibirding_t20_{uuid4().hex}"
    params = {"host": "127.0.0.1", "port": port, "user": username}
    with psycopg.connect(**params, dbname="postgres", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        try:
            url = f"postgresql+psycopg://{username}@127.0.0.1:{port}/{name}"
            if migrate:
                subprocess.run(
                    [sys.executable, "-m", "alembic", "upgrade", "head"],
                    cwd=ROOT, env={**os.environ, "DATABASE_URL": url},
                    capture_output=True, check=True,
                )
            yield url, {**params, "dbname": name}
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@contextlib.contextmanager
def backup_cli(action, bundle, url, media, *, password=PASSWORD, source=ROOT):
    command = [sys.executable, str(source / "scripts/backup.py"), action, str(bundle)]
    environment = {**os.environ, "DATABASE_URL": url, "VIBIRDING_MEDIA_DIR": str(media)}
    master, slave = pty.openpty()
    process = subprocess.Popen(
        command, cwd=source, env=environment, stdin=slave, stdout=slave, stderr=slave,
        start_new_session=True,
    )
    output = bytearray()

    def read_until(marker=None):
        deadline = time.monotonic() + 45
        while marker is None or marker not in output:
            remaining = deadline - time.monotonic()
            assert remaining > 0 and select.select([master], [], [], remaining)[0], "CLI timeout"
            try:
                chunk = os.read(master, 8192)
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                break
            if not chunk:
                break
            output.extend(chunk)

    def finish():
        read_until()
        transcript = bytes(output)
        TRANSCRIPTS.append(transcript)
        return process.wait(timeout=5), transcript.decode()

    try:
        for prompt in ("备份口令：", "再次输入备份口令：")[:2 if action == "export" else 1]:
            read_until(prompt.encode())
            assert prompt.encode() in output, "CLI did not prompt for a passphrase"
            assert not termios.tcgetattr(slave)[3] & termios.ECHO, "Passphrase input echoed"
            os.write(master, password.encode() + b"\n")
        # Close the extra slave descriptor so the master can detect child exit.
        os.close(slave)
        slave = None
        yield finish
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        os.close(master)
        if slave is not None:
            os.close(slave)


def run_cli(*args, **kwargs):
    with backup_cli(*args, **kwargs) as finish:
        return finish()


def database_state(params, tables=TABLES):
    with psycopg.connect(**params) as connection:
        return {
            table: connection.execute(
                sql.SQL("SELECT * FROM public.{} ORDER BY 1").format(sql.Identifier(table))
            ).fetchall()
            for table in tables
        }


def media_state(root):
    return {file.name: file_fingerprint(file) for file in root.iterdir()}


def seed(factory, original, legacy_only):
    species, session_id, linked_id, standalone_id, outing_id = (uuid4() for _ in range(5))
    moment = datetime(2023, 5, 1, tzinfo=timezone.utc)
    with factory.begin() as session:
        session.add(SpeciesRow(
            id=species, taxonomy_source="fixture", taxonomy_key="grey", canonical_chinese_name="灰喜鹊",
            scientific_name="Cyanopica cyanus", aliases=["合成别名"],
        ))
        batch = SessionRow(id=session_id, created_at=moment, raw_text=RAW_TEXT, status="completed")
        session.add_all([batch, OutingRow(id=outing_id, created_at=moment, title="合成经历")])
        session.flush()
        OutingRepository(session).add_memo(outing_id, batch)
        session.add_all([
            ObservationRow(id=linked_id, timestamp=moment, species="灰喜鹊", species_id=species,
                           identity_status="confirmed", session_id=session_id, raw_note=RAW_NOTE,
                           count=2, source="user", version=2),
            ObservationRow(id=standalone_id, timestamp=moment, species="旧记录", raw_note=NO_SESSION_NOTE,
                           source="user"),
            DialogueWriteAuditRow(
                id=uuid4(), executed_at=moment, intent="update_observation", target_id=linked_id,
                summary={"before": {"count": 1}, "after": {"count": 2}, "summary": {"species_label": "灰喜鹊"}},
            ),
        ])
    app = create_app(session_factory=factory, media_dir=original)
    photos = {}
    with TestClient(app) as client:
        for name, color in (("portable", "green"), ("legacy", "blue"), ("free", "red")):
            picture = jpeg(color)
            response = client.post("/api/media", files={"photo": (f"{name}.jpg", picture, "image/jpeg")})
            assert response.status_code == 201
            photos[name] = response.json(), picture
    with factory.begin() as session:
        rows = {row.original_filename: row for row in session.scalars(select_rows(PhotoRow))}
        for name in ("portable", "legacy"):
            row = rows[f"{name}.jpg"]
            row.observation_id, row.session_id, row.species_id = linked_id, session_id, species
        legacy = rows["legacy.jpg"]
        legacy.storage_path = str(original / legacy.storage_path)
        free = rows["free.jpg"]
        (original / free.storage_path).rename(legacy_only)
        free.storage_path = str(legacy_only)
    return linked_id, photos


def offline_identify(_self, image_path):
    path = Path(image_path)
    SEEN.append((path, path.read_bytes()))
    return BirdIdResult(
        status="identified",
        targets=[[BirdIdCandidate(species_label="灰喜鹊", scientific_name="Cyanopica cyanus", confidence=97)]],
    )


def check_photo_preview(result, photos):
    ids = [metadata["media_id"] for metadata, _ in photos.values()]
    assert result["job_status"] == "completed"
    assert [photo_id for draft in result["draft_observations"] for photo_id in draft["photo_ids"]] == ids
    assert result["warnings"] == [f"照片 {photo_id}：照片物种没有对应的文本草稿。" for photo_id in ids]


def check_read_paths(factory, root, photos, legacy_only):
    loaded = len(SEEN)
    with patch.dict(os.environ, VIBIRDING_MEDIA_DIR=str(root)):
        with TestClient(create_app(session_factory=factory)) as client:
            for photo, picture in photos.values():
                response = client.get(photo["url"])
                assert response.status_code == 200 and response.content == picture
                assert response.headers["Content-Type"] == "image/jpeg"
                assert client.head(photo["url"]).headers["ETag"] == response.headers["ETag"]
                assert client.get(photo["url"], headers={"If-None-Match": response.headers["ETag"]}).status_code == 304
            response = client.post("/api/parse", json={
                "text": "", "media_ids": [photo["media_id"] for photo, _ in photos.values()],
            })
            assert response.status_code == 200, response.text
            check_photo_preview(response.json(), photos)
    expected_paths = [
        (legacy_only if name == "free" else root / f"{photo['hash']}.jpg", picture)
        for name, (photo, picture) in photos.items()
    ]
    assert SEEN[loaded:] == expected_paths, SEEN[loaded:]


def concurrent_export(factory, database, moved, bundle):
    url, params = database
    pending = threading.Event()
    release = threading.Event()
    original = PhotoRepository.create_or_get

    def finish_upload(repository, metadata):
        row = original(repository, metadata)
        pending.set()
        assert release.wait(timeout=45), "Upload was never released"
        return row

    picture = jpeg("orange")
    with ThreadPoolExecutor(max_workers=1) as workers, patch.object(PhotoRepository, "create_or_get", finish_upload):
        upload = workers.submit(
            MediaStorageService(factory, moved).store, io.BytesIO(picture), "concurrent.jpg", "image/jpeg",
        )
        try:
            assert pending.wait(timeout=10), "Upload did not reach its pre-commit boundary"
            with backup_cli("export", bundle, url, moved) as finish:
                deadline = time.monotonic() + 15
                with psycopg.connect(**params, autocommit=True) as db:
                    while time.monotonic() < deadline:
                        waiting = db.execute(
                            "SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND objid = %s AND NOT granted",
                            (MEDIA_MAINTENANCE_LOCK_ID,),
                        ).fetchone()
                        if waiting:
                            break
                        time.sleep(0.05)
                    else:
                        raise AssertionError("Export never waited for the media lock")
                check("上传发布原件后、提交前，导出等待维护锁且未发布包", not bundle.exists())
                release.set()
                photo = upload.result(timeout=10)
                code, output = finish()
        finally:
            release.set()
    check("真实 CLI 加密导出成功", code == 0 and "备份导出完成" in output and bundle.is_file())
    return photo


def rewrite_archive(original, modified, entries):
    with tarfile.open(original, "r:") as source, tarfile.open(modified, "w") as target:
        for member in source:
            if member.name in entries:
                data = entries[member.name]
                if data is not None:
                    member.size = len(data)
                    target.addfile(member, io.BytesIO(data))
            else:
                with source.extractfile(member) as stream:
                    target.addfile(member, stream)


def rejected_bundles(root, bundle, guard, guard_root, manifest, tar_path):
    url, params = guard
    before = database_state(params), media_state(guard_root)
    corrupt = root / "truncated.gpg"
    corrupt.write_bytes(bundle.read_bytes()[:-23])
    cases = [
        ("截断密文包", corrupt, PASSWORD, "解密或完整性检查失败"),
        ("错误口令", bundle, "wrong-" + PASSWORD, "解密或完整性检查失败"),
    ]
    photo = f"media/{next(iter(manifest['photos']))}.jpg"
    wrong_counts = {**manifest, "table_counts": {**manifest["table_counts"], "observations": 99}}
    wrong_schema = {**manifest, "schema_version": "0003"}
    content_cases = [
        ("重新加密的缺件包", {photo: None}, "有缺件"),
        ("重新加密的坏照片", {photo: b"corrupted photo"}, "SHA-256 与清单不符"),
        ("重新加密的坏 dump", {DUMP: b"corrupted dump"}, "dump 的 SHA-256"),
        ("表计数与 dump 不一致", {MANIFEST: json.dumps(wrong_counts).encode()}, "表计数或照片集合"),
        ("不兼容的 schema 版本", {MANIFEST: json.dumps(wrong_schema).encode()}, "Alembic 版本"),
    ]
    for index, (label, entries, expected) in enumerate(content_cases):
        modified = root / f"bad-{index}.tar"
        rewritten = modified.with_suffix(".gpg")
        rewrite_archive(tar_path, modified, entries)
        crypt_file(modified, rewritten, PASSWORD, decrypt=False)
        cases.append((label, rewritten, PASSWORD, expected))
    for label, package, password, expected in cases:
        status, output = run_cli("restore", package, url, guard_root, password=password)
        check(f"{label}被拒绝，目标全部库行及媒体原字节保持不变", (
            status == 1 and expected in output and (database_state(params), media_state(guard_root)) == before
        ))
    status, output = run_cli("restore", bundle, url, guard_root)
    check("有效包也不会覆盖非空目标库", (
        status == 1 and "目标数据库须为空" in output and (database_state(params), media_state(guard_root)) == before
    ))


def browser_check(browser, factory, restored, observation_id, photos, base_log):
    start = len(SEEN)
    with patch.dict(os.environ, VIBIRDING_MEDIA_DIR=str(restored)), serve(
        create_app(session_factory=factory), base_log,
    ) as base, browser.new_context(viewport={"width": 1024, "height": 900}) as context:
        context.route("**/*", lambda route: (
            route.continue_() if route.request.url.startswith(f"{base}/") else route.abort()
        ))
        page = context.new_page()
        page.goto(f"{base}/observations?observation_id={observation_id}")
        expect(page.get_by_text(RAW_TEXT, exact=True)).to_be_visible()
        for name in ("portable", "legacy"):
            metadata, picture = photos[name]
            link = page.get_by_role("link", name=f"查看原图：{name}.jpg")
            expect(link).to_be_visible()
            with page.expect_popup() as popup:
                link.click()
            popup.value.wait_for_load_state()
            assert popup.value.url == f"{base}{metadata['url']}"
            popup.value.close()
            assert page.request.get(f"{base}{metadata['url']}").body() == picture
        check("异机等价实例的 Web 详情显示原文并可打开两张原图，字节一致", True)
        response = page.request.post(f"{base}/api/parse", data={
            "text": "", "media_ids": [metadata["media_id"] for metadata, _ in photos.values()],
        })
        assert response.ok, response.text()
        check_photo_preview(response.json(), photos)
        check("通过同源 Web API 离线重新整理，已归属与未归属照片均读自新根", (
            SEEN[start:] == [
                (restored / f"{metadata['hash']}.jpg", picture) for metadata, picture in photos.values()
            ]
        ))


def exercise(root, source, target, guard, rollback, browser):
    bundle = root / "backup.gpg"
    original, moved, restored, guard_root, rollback_root, archived = (
        root / name for name in ("original", "moved", "restored", "guard", "rollback", "archived")
    )
    legacy_only = root / "legacy-external.jpg"
    engines = [build_engine(url) for url, _ in (source, target)]
    source_factory, target_factory = map(build_session_factory, engines)
    try:
        linked_id, photos = seed(source_factory, original, legacy_only)
        check("新上传使用相对媒体根的稳定哈希文件名，夹具含两条历史绝对路径", (
            len(database_state(source[1])["photos"]) == 3
            and read_path(source[1], photos["portable"][0]["hash"]) == f"{photos['portable'][0]['hash']}.jpg"
            and read_path(source[1], photos["legacy"][0]["hash"]).startswith(str(original))
            and read_path(source[1], photos["free"][0]["hash"]) == str(legacy_only)
        ))
        check_read_paths(source_factory, original, photos, legacy_only)
        check("旧绝对路径兼容，原图 GET、HEAD、条件请求和离线识别均通过", True)
        original.rename(moved)
        check_read_paths(source_factory, moved, photos, legacy_only)
        check("媒体根整目录搬迁后重启，新路径与失效的旧绝对路径行仍可展示、识别", not original.exists())
        (moved / "orphan.jpg").write_bytes(jpeg("grey"))
        concurrent = concurrent_export(source_factory, source, moved, bundle)

        tar_path = root / "plain.tar"
        crypt_file(bundle, tar_path, PASSWORD, decrypt=True)
        with tarfile.open(tar_path, "r:") as archive:
            manifest = json.load(archive.extractfile(MANIFEST))
            members = set(archive.getnames())
        check("清单版本为 1 / 0007，导出含 4 张原件、经历关联和审计，排除孤儿文件", (
            manifest["format_version"] == 1 and manifest["schema_version"] == "0007"
            and manifest["table_counts"]["outings"] == manifest["table_counts"]["outing_memos"] == 1
            and manifest["table_counts"]["dialogue_write_audit"] == 1
            and len(manifest["photos"]) == 4 and concurrent.content_hash in manifest["photos"]
            and members == {DUMP, MANIFEST, *(f"media/{digest}.jpg" for digest in manifest["photos"])}
        ))
        portable, picture = photos["portable"]
        source_file = moved / f"{portable['hash']}.jpg"
        invalid_export = root / "invalid-export.gpg"
        try:
            source_file.write_bytes(b"invalid source original")
            status, output = run_cli("export", invalid_export, source[0], moved)
            check("源文件字节损坏时导出拒绝发布包", (
                status == 1 and "SHA-256 与清单不符" in output and not invalid_export.exists()
            ))
            source_file.unlink()
            status, output = run_cli("export", invalid_export, source[0], moved)
            check("源库引用的原件缺失时导出拒绝发布包", (
                status == 1 and "照片原件缺失" in output and not invalid_export.exists()
            ))
        finally:
            source_file.write_bytes(picture)
        moved.rename(archived)
        legacy_only.rename(archived / "old-external.jpg")
        before = database_state(source[1])
        check("恢复前所有源路径均已失效，目标是另一个端口及未使用的媒体根", (
            not original.exists() and not moved.exists() and not legacy_only.exists() and not restored.exists()
            and source[1]["port"] != target[1]["port"]
        ))
        guard_root.mkdir()
        (guard_root / "keep.jpg").write_bytes(jpeg("purple"))
        with psycopg.connect(**guard[1]) as connection:
            connection.execute(
                "INSERT INTO observations (id, timestamp, raw_note, source) VALUES (%s, now(), %s, 'user')",
                (uuid4(), "目标原有合成数据"),
            )
        rejected_bundles(root, bundle, guard, guard_root, manifest, tar_path)

        rollback_root.mkdir()
        reused = next(iter(manifest["photos"]))
        with tarfile.open(tar_path, "r:") as archive:
            (rollback_root / f"{reused}.jpg").write_bytes(archive.extractfile(f"media/{reused}.jpg").read())
        rollback_before = media_state(rollback_root)
        with psycopg.connect(**rollback[1]) as db:
            # Induce a real pg_restore failure after all media files have been published.
            db.execute("CREATE DOMAIN public.observations AS text")
        status, output = run_cli("restore", bundle, rollback[0], rollback_root)
        with psycopg.connect(**rollback[1]) as db:
            check("目标 pg_restore 实际失败后回滚数据库，且只清理本次发布的媒体", (
                status == 1 and "pg_restore 失败" in output
                and not db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall()
                and db.execute("SELECT to_regtype('public.observations')::text").fetchone() == ("observations",)
                and media_state(rollback_root) == rollback_before
            ))
        status, output = run_cli("restore", bundle, target[0], restored)
        check("真实 CLI 通过隔离校验后恢复到异路径目标", status == 0 and "备份恢复完成" in output)
        after = database_state(target[1])
        for table in TABLES:
            check(f"{table} 逐字段一致，恢复前后 {len(before[table])} → {len(after[table])} 行",
                  before[table] == after[table] and manifest["table_counts"][table] == len(after[table]))
        sequence = "SELECT last_value, is_called FROM observations_sequence_no_seq"
        check("观测插入序号的 identity 序列状态一致", (
            query_one(source[1], sequence) == query_one(target[1], sequence) == (2, True)
        ))
        check("恢复保留两条观测 UUID、各自原文、旧批次原文及无批次关系", (
            {row[0] for row in before["observations"]} == {row[0] for row in after["observations"]}
            and (RAW_TEXT,) == query_one(target[1], "SELECT raw_text FROM sessions WHERE client_token IS NULL")
            and (RAW_NOTE, True) == query_one(target[1], "SELECT raw_note, session_id IS NOT NULL FROM observations WHERE session_id IS NOT NULL")
            and (NO_SESSION_NOTE, None) == query_one(target[1], "SELECT raw_note, session_id FROM observations WHERE session_id IS NULL")
        ))
        check("照片 4/4 SHA-256 及字节数一致，已关联 2 张、未关联 2 张，旧路径文本保留", (
            media_state(restored) == {f"{digest}.jpg": (digest, size) for digest, size in manifest["photos"].items()}
            and (2, 2) == query_one(target[1], "SELECT count(observation_id), count(*) - count(observation_id) FROM photos")
            and read_path(target[1], photos["free"][0]["hash"]) == str(legacy_only)
        ))
        browser_check(browser, target_factory, restored, linked_id, photos, root / "vite.log")
        gpg_home = str(root / "empty-gpg")
        try:
            without_passphrase = subprocess.run(
                ["gpg", "--no-options", "--homedir", gpg_home, "--batch", "--no-tty",
                 "--pinentry-mode", "error", "--status-fd", "2", "--decrypt", str(bundle)],
                input=b"", capture_output=True, check=False,
            )
        finally:
            subprocess.run(["gpgconf", "--homedir", gpg_home, "--kill", "gpg-agent"], check=True)
        check("无口令的独立 GnuPG 进程无法解包，未产出明文", (
            without_passphrase.returncode != 0 and not without_passphrase.stdout
            and b"NEED_PASSPHRASE_SYM" in without_passphrase.stderr
        ))
        check("合成口令在操作日志、manifest、密文及完整解密 tar 的哨兵扫描均 0 命中", (
            not any(PASSWORD.encode() in data for data in [
                *TRANSCRIPTS, bundle.read_bytes(), tar_path.read_bytes(), json.dumps(manifest).encode(),
            ])
        ))
        check("恢复验证数据库已清理", (
            query_one(target[1], "SELECT count(*) FROM pg_database WHERE starts_with(datname, 'vibirding_verify_')") == (0,)
        ))
    finally:
        for engine in engines:
            engine.dispose()


def query_one(params, statement, values=()):
    with psycopg.connect(**params) as connection:
        return connection.execute(statement, values).fetchone()


def read_path(params, digest):
    return query_one(params, "SELECT storage_path FROM photos WHERE content_hash=%s", (digest,))[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-port", type=int, required=True)
    parser.add_argument("--target-port", type=int, required=True)
    parser.add_argument("--pg-user", default="vibirding")
    args = parser.parse_args()
    if args.source_port == args.target_port:
        parser.error("Use separate disposable instances")
    with contextlib.ExitStack() as cleanup:
        root = Path(cleanup.enter_context(TemporaryDirectory(prefix="vibirding-t20-")))
        (root / "empty-gpg").mkdir(mode=0o700)
        source = cleanup.enter_context(fixture_database(args.source_port, args.pg_user, migrate=True))
        target = cleanup.enter_context(fixture_database(args.target_port, args.pg_user))
        guard = cleanup.enter_context(fixture_database(args.target_port, args.pg_user, migrate=True))
        rollback = cleanup.enter_context(fixture_database(args.target_port, args.pg_user))
        playwright = cleanup.enter_context(sync_playwright())
        browser = playwright.chromium.launch()
        cleanup.callback(browser.close)
        with patch.object(BirdIdTool, "identify", offline_identify), patch(
            "vibirding.api.app.DeepSeekClient", side_effect=AssertionError("Unexpected provider"),
        ):
            exercise(root, source, target, guard, rollback, browser)
    assert len(CHECKS) == 35
    print(f"T-20: {len(CHECKS)}/35 passed")


if __name__ == "__main__":
    main()
