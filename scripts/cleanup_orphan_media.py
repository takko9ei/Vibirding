#!/usr/bin/env python
"""Report or remove aged files unreferenced by the photos table."""

from __future__ import annotations

import argparse
import os
import stat
import sys
from pathlib import Path
from time import time

from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vibirding import config  # noqa: E402
from vibirding.db.models import PhotoRow  # noqa: E402
from vibirding.db.session import build_session_factory  # noqa: E402
from vibirding.services.media import MEDIA_MAINTENANCE_LOCK_ID, MediaPaths  # noqa: E402

MIN_FILE_AGE_SECONDS = 24 * 60 * 60


def _raise_walk_error(error: OSError) -> None:
    raise error


def _scan(root: Path, references: set[Path], *, apply: bool) -> int:
    cutoff = time() - MIN_FILE_AGE_SECONDS
    count = 0
    for folder, dirs, files, fd in os.fwalk(root, follow_symlinks=False, onerror=_raise_walk_error):
        dirs.sort()
        for name in sorted(dirs + files):
            path = Path(folder) / name
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(info.st_mode):
                continue
            action = "保留"
            if stat.S_ISLNK(info.st_mode):
                reason = "符号链接"
            elif not stat.S_ISREG(info.st_mode):
                reason = "非普通文件"
            elif path in references:
                reason = "有数据库引用"
            elif max(info.st_mtime, info.st_ctime) > cutoff:
                reason = "24 小时宽限期内"
            else:
                reason = "无数据库引用，已过 24 小时宽限期"
                action = "预演删除"
                if apply:
                    try:
                        current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                        if (
                            current.st_dev != info.st_dev
                            or current.st_ino != info.st_ino
                            or current.st_ctime_ns != info.st_ctime_ns
                            or current.st_mtime_ns != info.st_mtime_ns
                        ):
                            print(f"保留\t{path}\t{info.st_size} 字节\t扫描后文件已变化")
                            continue
                        os.unlink(name, dir_fd=fd)
                    except FileNotFoundError:
                        continue
                    action = "已删除"
                count += 1
            print(f"{action}\t{path}\t{info.st_size} 字节\t{reason}")
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="查找超过 24 小时且无数据库引用的本地媒体")
    parser.add_argument("--apply", action="store_true", help="删除匹配文件，默认只报告")
    args = parser.parse_args()
    root = config.load_media_dir().absolute()
    try:
        root_stat = root.lstat()
    except FileNotFoundError:
        print(f"媒体目录不存在：{root}。共 0 个候选文件。")
        return 0
    if not stat.S_ISDIR(root_stat.st_mode):
        print(f"媒体根目录必须是实际目录：{root}", file=sys.stderr)
        return 1
    if not hasattr(os, "fwalk"):
        print("清理需要支持目录文件描述符的 POSIX 文件系统。", file=sys.stderr)
        return 1

    with build_session_factory().begin() as session:
        if args.apply:
            session.execute(select(func.pg_advisory_xact_lock(MEDIA_MAINTENANCE_LOCK_ID)))
        paths = MediaPaths(root)
        references: set[Path] = set()
        for storage_path, content_hash in session.execute(select(PhotoRow.storage_path, PhotoRow.content_hash)):
            references.update(Path(os.path.abspath(path)) for path in paths.references(content_hash, storage_path))
        count = _scan(root, references, apply=args.apply)
    print(f"{'实际删除' if args.apply else '预演候选'} {count} 个文件。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
