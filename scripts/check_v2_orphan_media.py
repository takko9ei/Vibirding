#!/usr/bin/env python
"""Verify orphan media cleanup with scratch files and an isolated PostgreSQL schema."""

from __future__ import annotations

import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import cleanup_orphan_media  # noqa: E402
from scripts.db_test_support import temporary_schema  # noqa: E402
from vibirding.db.models import PhotoRow  # noqa: E402
from vibirding.services.media import MEDIA_MAINTENANCE_LOCK_ID, MediaStorageService  # noqa: E402


def run_cli(*args):
    output = StringIO()
    with (
        patch.object(sys, "argv", ["cleanup_orphan_media.py", *args]),
        redirect_stdout(output),
        redirect_stderr(output),
    ):
        result = cleanup_orphan_media.main()
    return result, output.getvalue()


def check(condition, description):
    assert condition, description
    print(f"[PASS] {description}")


def main():
    with TemporaryDirectory(prefix="vibirding-orphan-media-") as scratch:
        folder = Path(scratch)
        root = folder / "media"
        root.mkdir()
        subdir = root / "nested"
        subdir.mkdir()
        orphan = root / "orphan.jpg"
        nested = subdir / ".upload-interrupted.tmp"
        recent = root / "recent.jpg"
        outside = folder / "outside.jpg"
        for path in (orphan, nested, recent, outside):
            path.write_bytes(b"fixture")
        clock = time() + 2 * 24 * 60 * 60
        os.utime(recent, (clock, clock))
        link = root / "outside-link.jpg"
        directory_link = root / "outside-directory"
        link.symlink_to(outside)
        directory_link.symlink_to(folder, target_is_directory=True)
        fifo = root / "pipe"
        os.mkfifo(fifo)

        with temporary_schema("orphan_media") as factory:
            replace = os.replace

            def publish(source, destination):
                with factory() as session:
                    assert session.scalar(select(func.pg_try_advisory_xact_lock(MEDIA_MAINTENANCE_LOCK_ID))) is False
                replace(source, destination)

            with patch.object(os, "replace", side_effect=publish) as publish_mock:
                photo = MediaStorageService(factory, root).store(
                    BytesIO(b"\xff\xd8\xfffixture"), "stored.jpg", "image/jpeg",
                )
            check(publish_mock.call_count == 1, "上传发布文件时持有与清理互斥的事务锁")
            reference = root / photo.storage_path
            assert photo.storage_path == f"{photo.content_hash}.jpg"
            protected = root / (("2" * 64) + ".jpg")
            protected.write_bytes(b"hash reference")
            with factory.begin() as session:
                session.add(PhotoRow(
                    id=uuid4(), content_hash="2" * 64, storage_path=str(outside),
                    original_filename="stored-elsewhere.jpg", mime_type="image/jpeg",
                    size_bytes=7,
                ))

            with (
                patch.object(cleanup_orphan_media.config, "MEDIA_DIR", root),
                patch.object(cleanup_orphan_media, "build_session_factory", return_value=factory),
                patch.object(cleanup_orphan_media, "time", return_value=clock),
            ):
                result, report = run_cli()
                check(result == 0 and orphan.exists() and nested.exists(), "默认预演不删除文件")
                check("orphan.jpg" in report and "7 字节" in report and "无数据库引用" in report,
                      "预演报告路径、大小和判断原因")
                check("recent.jpg" in report and "宽限期" in report, "记录宽限期内的文件")
                check("outside-link.jpg" in report and "outside-directory" in report and "符号链接" in report,
                      "记录且跳过文件和目录符号链接")

                unlink = os.unlink

                def delete(name, *, dir_fd):
                    with factory() as session:
                        assert session.scalar(
                            select(func.pg_try_advisory_xact_lock_shared(MEDIA_MAINTENANCE_LOCK_ID))
                        ) is False
                    unlink(name, dir_fd=dir_fd)

                with patch.object(os, "unlink", side_effect=delete) as deletion_mock:
                    result, report = run_cli("--apply")
                check(deletion_mock.call_count == 2, "apply 删除时持有排他事务锁")
                check(result == 0 and not orphan.exists() and not nested.exists(), "apply 删除未引用的过期普通文件")
                check(reference.exists() and protected.exists(), "保留未归属照片的路径和哈希引用")
                check(recent.exists() and outside.exists() and link.is_symlink() and directory_link.is_symlink(),
                      "apply 不删除新文件、符号链接或外部目标")
                check(fifo.exists() and subdir.is_dir(), "apply 不删除特殊文件或目录")
                with factory() as session:
                    check(len(session.scalars(select(PhotoRow.id)).all()) == 2, "清理不修改数据库引用")
                check(run_cli("--apply")[0] == 0, "重复 apply 可安全执行")

                with patch.object(cleanup_orphan_media.config, "MEDIA_DIR", directory_link):
                    check(run_cli("--apply")[0] != 0 and outside.exists(), "拒绝以符号链接作为媒体根目录")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
