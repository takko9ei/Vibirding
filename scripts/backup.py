#!/usr/bin/env python
"""Export and restore a password-encrypted Vibirding backup."""

from __future__ import annotations

import argparse
import getpass
import os
import shutil
import subprocess
import sys
import tarfile
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Annotated, Literal
from uuid import uuid4

import psycopg
from alembic.config import Config
from alembic.script import ScriptDirectory
from psycopg import Connection, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vibirding import config  # noqa: E402
from vibirding.services.media import (  # noqa: E402
    MEDIA_MAINTENANCE_LOCK_ID,
    PHOTO_HASH_PATTERN,
    MediaPaths,
    file_fingerprint,
    is_regular_file,
    media_filename,
)

TABLES = (
    "alembic_version", "dialogue_write_audit", "observations", "outing_memos", "outings", "photos", "sessions", "species",
)
DUMP = "database.dump"
MANIFEST = "manifest.json"

Digest = Annotated[str, Field(pattern=f"^{PHOTO_HASH_PATTERN}$")]
NonnegativeInt = Annotated[int, Field(ge=0)]
PositiveInt = Annotated[int, Field(gt=0)]


class BackupError(RuntimeError):
    """An operator-facing failure without private data or credentials."""


class BackupManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    format_version: Literal[1]
    schema_version: str
    table_counts: dict[str, NonnegativeInt]
    dump_sha256: Digest
    photos: dict[Digest, PositiveInt]


def schema_head() -> str:
    migration_config = Config(ROOT / "alembic.ini")
    migration_config.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    head = ScriptDirectory.from_config(migration_config).get_current_head()
    if head is None:
        raise BackupError("找不到当前 Alembic 版本。")
    return head


def database_connection_string() -> str:
    configured = config.load_database_url()
    if not configured:
        raise BackupError("请配置指向专用 Vibirding 数据库的 DATABASE_URL。")
    url = make_url(configured)
    if url.get_backend_name() != "postgresql" or not url.database:
        raise BackupError("DATABASE_URL 必须指定 PostgreSQL 数据库。")
    parameters = url.translate_connect_args(username="user", database="dbname")
    parameters.update(url.query)
    return make_conninfo(**parameters)


def run_pg(tool: str, dsn: str, *arguments: str) -> None:
    parameters = conninfo_to_dict(dsn)
    password = parameters.pop("password", None)
    environment = os.environ.copy()
    if password is not None:
        environment["PGPASSWORD"] = password
    result = subprocess.run(
        [tool, "--no-password", "--dbname", make_conninfo(**parameters), *arguments],
        env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    if result.returncode:
        raise BackupError(f"{tool} 失败，请检查本地 PostgreSQL 16、权限及可用空间。")


@contextmanager
def locked_database(dsn: str) -> Iterator[Connection]:
    with psycopg.connect(dsn, autocommit=True) as connection:
        if connection.info.server_version // 10000 != 16:
            raise BackupError("备份格式 1 需要 PostgreSQL 16 服务端。")
        # Acquire outside the repeatable-read transaction so waiting cannot age its snapshot.
        connection.execute("SELECT pg_advisory_lock(%s)", (MEDIA_MAINTENANCE_LOCK_ID,))
        yield connection


def inventory(connection: Connection) -> tuple[str, dict[str, int], list[tuple[str, str, int]]]:
    schemas = connection.execute(
        "SELECT nspname FROM pg_catalog.pg_namespace "
        "WHERE left(nspname, 3) <> 'pg_' AND nspname <> 'information_schema'"
    ).fetchall()
    if schemas != [("public",)]:
        raise BackupError("请使用仅含 public 应用 schema 的专用 Vibirding 数据库。")
    tables = connection.execute(
        "SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname = 'public' ORDER BY tablename"
    ).fetchall()
    if tuple(name for (name,) in tables) != TABLES:
        raise BackupError("数据库表集合与 Vibirding 备份格式不符。")
    revisions = connection.execute("SELECT version_num FROM public.alembic_version").fetchall()
    if revisions != [(schema_head(),)]:
        raise BackupError("数据库的 Alembic 版本与当前程序不符。")
    counts = {
        name: connection.execute(
            sql.SQL("SELECT count(*) FROM public.{}").format(sql.Identifier(name))
        ).fetchone()[0]
        for name in TABLES
    }
    photos = connection.execute(
        "SELECT content_hash, storage_path, size_bytes FROM public.photos ORDER BY content_hash"
    ).fetchall()
    return revisions[0][0], counts, photos


def verify_photo(path: Path, digest: str, size: int) -> None:
    if not is_regular_file(path) or file_fingerprint(path) != (digest, size):
        raise BackupError("照片原件缺失，或其字节数、SHA-256 与清单不符。")


def collect_backup(dsn: str, media: MediaPaths, staging: Path) -> BackupManifest:
    with locked_database(dsn) as connection, connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        snapshot = connection.execute("SELECT pg_export_snapshot()").fetchone()[0]
        version, counts, rows = inventory(connection)
        # A whole dedicated database dump reuses the standard public schema on restore.
        run_pg(
            "pg_dump", dsn, "--format=custom", "--no-acl",
            f"--snapshot={snapshot}", "--file", str(staging / DUMP),
        )
        (staging / "media").mkdir()
        photos = {}
        for digest, stored_path, size in rows:
            source = media.locate(digest, stored_path, size)
            if source is None:
                raise BackupError("数据库引用的照片原件缺失或旧路径不再指向有效原件。")
            destination = staging / "media" / media_filename(digest)
            shutil.copyfile(source, destination)
            verify_photo(destination, digest, size)
            photos[digest] = size
    return BackupManifest(
        format_version=1, schema_version=version, table_counts=counts,
        dump_sha256=file_fingerprint(staging / DUMP)[0], photos=photos,
    )


def crypt_file(source: Path, destination: Path, passphrase: str, *, decrypt: bool) -> None:
    # Use a fresh GnuPG home, disable caching and pass the secret through an anonymous pipe.
    with TemporaryDirectory(prefix="vibirding-gpg-") as home:
        try:
            result = subprocess.run(
                [
                    "gpg", "--no-options", "--homedir", home, "--batch", "--no-tty",
                    "--pinentry-mode", "loopback", "--no-symkey-cache", "--passphrase-fd", "0",
                    "--status-fd", "1", "--output", str(destination),
                    *(["--decrypt"] if decrypt else ["--cipher-algo", "AES256", "--symmetric"]),
                    str(source),
                ],
                input=(passphrase + "\n").encode("utf-8"), stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, check=False,
            )
        finally:
            subprocess.run(
                ["gpgconf", "--homedir", home, "--kill", "gpg-agent"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
    if decrypt:
        status = result.stdout.splitlines()
        if result.returncode or not {
            b"[GNUPG:] DECRYPTION_OKAY", b"[GNUPG:] GOODMDC",
        }.issubset(status):
            raise BackupError("解密或完整性检查失败，请核对口令与备份文件。")
    elif result.returncode:
        raise BackupError("加密失败，未发布备份文件。")


def archive_members(manifest: BackupManifest) -> set[str]:
    return {MANIFEST, DUMP, *(f"media/{media_filename(digest)}" for digest in manifest.photos)}


def sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def export_backup(dsn: str, media: MediaPaths, bundle: Path, passphrase: str, staging: Path) -> None:
    if bundle.exists() or bundle.is_symlink():
        raise BackupError("输出路径已存在，请指定新的备份文件名。")
    manifest = collect_backup(dsn, media, staging)
    (staging / MANIFEST).write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
    tar_path = staging / "bundle.tar"
    with tarfile.open(tar_path, "w") as archive:
        for name in sorted(archive_members(manifest)):
            archive.add(staging / name, arcname=name, recursive=False)

    # The encrypted file is built alongside the destination for atomic, no-clobber publication.
    with TemporaryDirectory(prefix=".vibirding-export-", dir=bundle.parent) as output:
        encrypted = Path(output) / "bundle.gpg"
        crypt_file(tar_path, encrypted, passphrase, decrypt=False)
        encrypted.chmod(0o600)
        with encrypted.open("rb") as stream:
            os.fsync(stream.fileno())
        try:
            os.link(encrypted, bundle)
        except FileExistsError:
            raise BackupError("输出路径已存在，请指定新的备份文件名。") from None
        sync_directory(bundle.parent)


def unpack_backup(tar_path: Path, staging: Path) -> BackupManifest:
    (staging / "media").mkdir()
    members = set()
    with tarfile.open(tar_path, "r:") as archive:
        for member in archive:
            name = member.name
            if (
                member.type != tarfile.REGTYPE
                or name in members
                or (name not in (MANIFEST, DUMP) and not valid_media_member(name))
            ):
                raise BackupError("备份有重复、不安全或不支持的成员。")
            members.add(name)
            with archive.extractfile(member) as source, (staging / name).open("xb") as target:
                shutil.copyfileobj(source, target)
    if MANIFEST not in members:
        raise BackupError("备份清单缺失。")
    manifest = BackupManifest.model_validate_json((staging / MANIFEST).read_bytes())
    if manifest.schema_version != schema_head():
        raise BackupError("备份的 Alembic 版本与当前程序不符。")
    if members != archive_members(manifest):
        raise BackupError("备份成员与清单不符，有缺件或多余文件。")
    if file_fingerprint(staging / DUMP)[0] != manifest.dump_sha256:
        raise BackupError("数据库 dump 的 SHA-256 与清单不符。")
    for digest, size in manifest.photos.items():
        verify_photo(staging / "media" / media_filename(digest), digest, size)
    return manifest


def valid_media_member(name: str) -> bool:
    folder, _, filename = name.partition("/")
    if folder != "media":
        return False
    try:
        return filename == media_filename(filename.removesuffix(".jpg"))
    except ValueError:
        return False


def restore_dump(dsn: str, dump: Path) -> None:
    run_pg(
        "pg_restore", dsn, "--single-transaction", "--no-owner", "--no-acl",
        "--no-tablespaces", str(dump),
    )


def verify_dump(dsn: str, dump: Path, manifest: BackupManifest) -> None:
    scratch_db = f"vibirding_verify_{uuid4().hex}"
    admin_dsn = make_conninfo(dsn, dbname="postgres")
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(scratch_db)))
        try:
            scratch_dsn = make_conninfo(dsn, dbname=scratch_db)
            restore_dump(scratch_dsn, dump)
            with psycopg.connect(scratch_dsn) as scratch:
                version, counts, photos = inventory(scratch)
            if (
                version != manifest.schema_version
                or counts != manifest.table_counts
                or {digest: size for digest, _, size in photos} != manifest.photos
            ):
                raise BackupError("数据库 dump 的版本、表计数或照片集合与清单不符。")
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(scratch_db)))


def database_is_empty(connection: Connection) -> bool:
    return connection.execute(
        """SELECT NOT EXISTS (
            SELECT FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE left(n.nspname, 3) <> 'pg_' AND n.nspname <> 'information_schema'
            AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
        )"""
    ).fetchone()[0]


def publish_media(staging: Path, root: Path, manifest: BackupManifest, created: list[Path]) -> None:
    expected = {media_filename(digest): (digest, size) for digest, size in manifest.photos.items()}
    for path in root.iterdir():
        if path.name not in expected:
            raise BackupError("目标媒体目录须为空，或仅含同一备份中已核验的文件。")
        verify_photo(path, *expected[path.name])
    for filename in sorted(expected):
        destination = root / filename
        if destination.exists():
            continue
        with NamedTemporaryFile(dir=root, prefix=".restore-") as pending:
            with (staging / "media" / filename).open("rb") as source:
                shutil.copyfileobj(source, pending)
            pending.flush()
            os.fsync(pending.fileno())
            os.link(pending.name, destination)
            created.append(destination)
    sync_directory(root)


def restore_backup(dsn: str, media: MediaPaths, bundle: Path, passphrase: str, staging: Path) -> None:
    tar_path = staging / "bundle.tar"
    crypt_file(bundle, tar_path, passphrase, decrypt=True)
    manifest = unpack_backup(tar_path, staging)
    verify_dump(dsn, staging / DUMP, manifest)
    with locked_database(dsn) as target:
        if not database_is_empty(target):
            raise BackupError("目标数据库须为空，请选择专用的新数据库。")
        root = media.root
        root_existed = root.exists()
        root.mkdir(exist_ok=True)
        published: list[Path] = []
        restoring = False
        restore_name = f"vibirding_restore_{uuid4().hex}"
        try:
            publish_media(staging, root, manifest, published)
            if not root_existed:
                sync_directory(root.parent)
            restoring = True
            restore_dump(make_conninfo(dsn, application_name=restore_name), staging / DUMP)
        except BaseException:
            if restoring:
                # If the client disconnected during commit, keep photos until the outcome is known.
                try:
                    active = target.execute(
                        "SELECT 1 FROM pg_catalog.pg_stat_activity "
                        "WHERE datname = current_database() AND application_name = %s",
                        (restore_name,),
                    ).fetchone()
                    safe_to_remove = active is None and database_is_empty(target)
                except psycopg.Error:
                    safe_to_remove = False
                if not safe_to_remove:
                    raise BackupError("无法确认目标库是否提交。已保留媒体，请先核验目标库再处理。") from None
            for path in published:
                path.unlink()
            if not root_existed:
                root.rmdir()
            sync_directory(root if root_existed else root.parent)
            raise


def prompt_passphrase(*, confirm: bool) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            passphrase = getpass.getpass("备份口令：")
            if confirm and passphrase != getpass.getpass("再次输入备份口令："):
                raise BackupError("两次口令不同。")
        except (EOFError, getpass.GetPassWarning):
            raise BackupError("需要可隐藏输入的交互终端来输入备份口令。") from None
    if not passphrase or any(character in passphrase for character in ("\r", "\n", "\0")):
        raise BackupError("备份口令必须是非空单行。")
    return passphrase


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("export", "restore"))
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    try:
        for tool in ("gpg", "gpgconf", "pg_dump", "pg_restore"):
            if not shutil.which(tool):
                raise BackupError("需要 GnuPG 及 PostgreSQL 16 客户端，请检查 PATH。")
        dsn = database_connection_string()
        passphrase = prompt_passphrase(confirm=args.action == "export")
        media = MediaPaths(config.load_media_dir())
        operation = export_backup if args.action == "export" else restore_backup
        with TemporaryDirectory(prefix="vibirding-backup-") as staging:
            operation(dsn, media, args.bundle.absolute(), passphrase, Path(staging))
    except BackupError as error:
        print(f"备份操作失败。{error}", file=sys.stderr)
        return 1
    except (ValidationError, tarfile.TarError):
        print("备份操作失败。清单格式不符或归档损坏。", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError, ValueError):
        print("备份操作失败。请检查数据库配置、权限、路径与磁盘空间。", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n备份操作已取消。", file=sys.stderr)
        return 130
    print("备份导出完成。" if args.action == "export" else "备份恢复完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
