#!/usr/bin/env python
"""Verify the full Alembic migration chain in a disposable PostgreSQL schema."""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateSchema, DropSchema

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from vibirding import config as app_config  # noqa: E402
from vibirding.db.models import Base  # noqa: E402
from vibirding.db.session import build_engine  # noqa: E402

EXPECTED_COLUMNS = {
    "id", "sequence_no", "timestamp", "place", "obs_date", "time_of_day",
    "species", "count", "behavior", "raw_note", "confidence", "source",
    "flags", "user_id", "species_id", "session_id", "version",
    "identity_status", "unresolved_species_id",
}
EXPECTED_SPECIES_COLUMNS = {
    "id", "canonical_chinese_name", "scientific_name", "taxonomy_source",
    "taxonomy_key", "aliases",
}
CONFIRMATION_COLUMNS = {"client_token", "confirmation_hash", "confirmation_result"}
EXPECTED_SESSION_COLUMNS = {"id", "created_at", "raw_text", "status", "user_id"} | CONFIRMATION_COLUMNS
OUTING_COLUMNS = {
    "outings": {"id", "created_at", "title", "place", "obs_date"},
    "outing_memos": {"id", "outing_id"},
}
EXPECTED_PHOTO_COLUMNS = {
    "id", "content_hash", "storage_path", "original_filename", "mime_type",
    "size_bytes", "species_label", "scientific_name", "confidence",
    "provider_candidate_id", "species_id", "session_id", "observation_id",
}


def _schema_url(database_url: str, schema: str) -> str:
    url = make_url(database_url).update_query_dict(
        {"options": f"-csearch_path={schema}"}
    )
    return url.render_as_string(hide_password=False)


def legacy_snapshot(engine):
    """Compare every pre-D3 field and association across revisions."""
    with engine.connect() as connection:
        return {
            table: connection.scalars(text(
                f"SELECT to_jsonb(row) - 'identity_status' - 'unresolved_species_id' - 'outing_memo_id' "
                f"FROM {table} AS row ORDER BY id"
            )).all()
            for table in ("observations", "species", "sessions", "photos")
        }


def main() -> int:
    database_url = app_config.load_database_url()
    if not database_url:
        print("FAIL  DATABASE_URL 未设置")
        return 2

    schema = f"migration_{uuid.uuid4().hex}"
    admin_engine = build_engine(database_url)
    old_url = os.environ.get("DATABASE_URL")
    results: list[tuple[str, bool, str]] = []

    def check(name: str, passed: bool, detail: str = "") -> None:
        results.append((name, bool(passed), detail))

    try:
        with admin_engine.begin() as connection:
            connection.execute(CreateSchema(schema))

        isolated_url = _schema_url(database_url, schema)
        os.environ["DATABASE_URL"] = isolated_url
        alembic_config = Config(str(ROOT / "alembic.ini"))
        test_engine = build_engine(isolated_url)
        command.upgrade(alembic_config, "0003")
        fixture_id = uuid.uuid4()
        with test_engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO sessions (id, created_at, raw_text, status) "
                "VALUES (:id, now(), '旧批次原文', 'completed')"
            ), {"id": fixture_id})
            connection.execute(text(
                "INSERT INTO observations (id, timestamp, raw_note, source, session_id) "
                "VALUES (:id, now(), '旧观测', 'user', :id)"
            ), {"id": fixture_id})
        command.upgrade(alembic_config, "0004")
        linked_id = uuid.uuid4()
        with test_engine.begin() as connection:
            parameters = {"id": linked_id}
            connection.execute(text(
                "INSERT INTO sessions (id, created_at, raw_text, status, client_token, "
                "confirmation_hash, confirmation_result) "
                "VALUES (:id, now(), '已确认原文', 'completed', :id, 'old-hash', '{\"created\":[]}'::jsonb)"
            ), parameters)
            connection.execute(text(
                "INSERT INTO species (id, canonical_chinese_name, taxonomy_source, taxonomy_key) "
                "VALUES (:id, '规范名', 'ebird', 'synthetic-bird')"
            ), parameters)
            connection.execute(text(
                "INSERT INTO observations (id, timestamp, species, species_id, obs_date, "
                "raw_note, source, session_id) "
                "VALUES (:id, now(), '旧别名', :id, '2025-02-30', '关联原文', 'user', :id)"
            ), parameters)
            connection.execute(text(
                "INSERT INTO photos (id, content_hash, storage_path, original_filename, "
                "mime_type, size_bytes, species_id, session_id, observation_id) "
                "VALUES (:id, 'synthetic', '/old/synthetic.jpg', '旧照片.jpg', "
                "'image/jpeg', 4, :id, :id, :id)"
            ), parameters)
        original = legacy_snapshot(test_engine)
        command.upgrade(alembic_config, "head")
        inspector = inspect(test_engine)
        tables = set(inspector.get_table_names())
        columns = {column["name"]: column for column in inspector.get_columns("observations")}
        species_columns = {
            column["name"]: column for column in inspector.get_columns("species")
        }
        session_columns = {
            column["name"]: column for column in inspector.get_columns("sessions")
        }
        photo_columns = {
            column["name"]: column for column in inspector.get_columns("photos")
        }
        orm_columns = set(Base.metadata.tables["observations"].columns.keys())
        orm_species_columns = set(Base.metadata.tables["species"].columns.keys())
        orm_session_columns = set(Base.metadata.tables["sessions"].columns.keys())
        orm_photo_columns = set(Base.metadata.tables["photos"].columns.keys())
        with test_engine.connect() as connection:
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()

            version, token = connection.execute(text(
                "SELECT observations.version, sessions.client_token FROM observations "
                "JOIN sessions ON observations.session_id = sessions.id WHERE observations.id = :id"
            ), {"id": fixture_id}).one()

        check("migration 到达 0007 head", revision == "0007", str(revision))
        check("旧观测从版本 1 开始且旧批次令牌为空", version == 1 and token is None)
        check("创建 observations 表", "observations" in tables, str(tables))
        check("创建 species 表", "species" in tables, str(tables))
        check("创建 sessions/photos 表", {"sessions", "photos"}.issubset(tables), str(tables))
        check("migration 列集合正确", set(columns) == EXPECTED_COLUMNS, str(set(columns)))
        check("migration 与 ORM 列一致", set(columns) == orm_columns, str(orm_columns))
        check(
            "species migration 列集合正确",
            set(species_columns) == EXPECTED_SPECIES_COLUMNS,
            str(set(species_columns)),
        )
        check(
            "species migration 与 ORM 列一致",
            set(species_columns) == orm_species_columns,
            str(orm_species_columns),
        )
        check("sessions migration 列集合正确",
              set(session_columns) == EXPECTED_SESSION_COLUMNS | {"outing_memo_id"}, str(set(session_columns)))
        check("sessions migration 与 ORM 列一致", set(session_columns) == orm_session_columns, str(orm_session_columns))
        check("photos migration 列集合正确", set(photo_columns) == EXPECTED_PHOTO_COLUMNS, str(set(photo_columns)))
        check("photos migration 与 ORM 列一致", set(photo_columns) == orm_photo_columns, str(orm_photo_columns))
        check("id 使用 UUID", columns["id"]["type"].__class__.__name__ == "UUID")
        check("flags 使用 JSONB", columns["flags"]["type"].__class__.__name__ == "JSONB")
        check("flags 默认空 JSONB", "[]" in str(columns["flags"].get("default")))
        check("sequence_no 是 identity", columns["sequence_no"].get("identity") is not None)
        check("raw_note/source 非空",
              not columns["raw_note"]["nullable"] and not columns["source"]["nullable"])
        check("species.aliases 使用 JSONB", species_columns["aliases"]["type"].__class__.__name__ == "JSONB")
        check("observations.species_id 可空", columns["species_id"]["nullable"] is True)
        foreign_keys = inspector.get_foreign_keys("observations")
        species_fk = next(
            (fk for fk in foreign_keys if fk["constrained_columns"] == ["species_id"]),
            None,
        )
        check(
            "species_id 外键 ON DELETE SET NULL",
            species_fk is not None
            and species_fk["referred_table"] == "species"
            and species_fk.get("options", {}).get("ondelete") == "SET NULL",
            str(species_fk),
        )
        observation_fks = {tuple(fk["constrained_columns"]): fk for fk in foreign_keys}
        check(
            "observations.session_id 外键 ON DELETE SET NULL",
            ("session_id",) in observation_fks
            and observation_fks[("session_id",)]["referred_table"] == "sessions"
            and observation_fks[("session_id",)].get("options", {}).get("ondelete") == "SET NULL",
            str(observation_fks.get(("session_id",))),
        )
        photo_fks = {tuple(fk["constrained_columns"]): fk for fk in inspector.get_foreign_keys("photos")}
        check("photos 三个外键存在", set(photo_fks) == {("species_id",), ("session_id",), ("observation_id",)}, str(photo_fks))
        photo_uniques = inspector.get_unique_constraints("photos")
        check("photos.content_hash 唯一", any(item["column_names"] == ["content_hash"] for item in photo_uniques), str(photo_uniques))
        check("sessions.client_token UUID 唯一且可空",
              session_columns["client_token"]["type"].__class__.__name__ == "UUID"
              and session_columns["client_token"]["nullable"]
              and any(item["column_names"] == ["client_token"] for item in inspector.get_unique_constraints("sessions")))
        check("sessions.confirmation_result 使用 JSONB",
              session_columns["confirmation_result"]["type"].__class__.__name__ == "JSONB")
        check("observations.version 非空、默认 1 且有正数约束",
              not columns["version"]["nullable"] and str(columns["version"]["default"]) == "1"
              and any(item["name"] == "ck_observations_version_positive"
                      for item in inspector.get_check_constraints("observations")))

        with test_engine.begin() as connection:
            statuses = dict(connection.execute(text(
                "SELECT id, identity_status FROM observations"
            )).all())
            try:
                with connection.begin_nested():
                    connection.execute(text("UPDATE observations SET identity_status = 'unknown'"))
            except IntegrityError as error:
                constraint_enforced = error.orig.diag.constraint_name == "ck_observations_identity_status"
            else:
                constraint_enforced = False
        check("身份状态非空、默认 unmapped、拒绝非法值；待复核提交 ID 为可空 UUID",
              constraint_enforced and not columns["identity_status"]["nullable"]
              and "unmapped" in str(columns["identity_status"]["default"])
              and columns["unresolved_species_id"]["nullable"]
              and columns["unresolved_species_id"]["type"].__class__.__name__ == "UUID")
        check("0005 按旧物种 ID 是否存在回填",
              statuses == {fixture_id: "unmapped", linked_id: "pending_review"})
        check("0005 前向保留所有原字段、UUID、原文和关系", legacy_snapshot(test_engine) == original)

        check("0006 出行与备忘两表的迁移列和 ORM 一致", all(
            {column["name"] for column in inspector.get_columns(table)}
            == set(Base.metadata.tables[table].columns.keys()) == expected
            for table, expected in OUTING_COLUMNS.items()
        ))
        check("0006 归属外键、索引和可空列", session_columns["outing_memo_id"]["nullable"] and all(
            any(fk["constrained_columns"] == [column] and fk["referred_table"] == target
                and fk["options"].get("ondelete") == "RESTRICT" for fk in inspector.get_foreign_keys(table))
            and any(index["column_names"] == [column] for index in inspector.get_indexes(table))
            for table, column, target in (
                ("sessions", "outing_memo_id", "outing_memos"),
                ("outing_memos", "outing_id", "outings"),
            )
        ))
        check("0006 首次确认批次由备忘外键保护", any(
            fk["constrained_columns"] == ["id"] and fk["referred_table"] == "sessions"
            and fk["options"].get("ondelete") == "RESTRICT"
            for fk in inspector.get_foreign_keys("outing_memos")
        ))
        with test_engine.begin() as connection:
            check("0006 不回填已有批次或创建经历", (
                connection.scalar(text("SELECT count(*) FROM sessions WHERE outing_memo_id IS NOT NULL")) == 0
                and connection.scalar(text("SELECT count(*) FROM outings")) == 0
                and connection.scalar(text("SELECT count(*) FROM outing_memos")) == 0
            ))
            connection.execute(text("INSERT INTO outings (id, created_at, title) VALUES (:id, now(), '出行')"),
                               {"id": fixture_id})
            connection.execute(text("INSERT INTO outing_memos (id, outing_id) VALUES (:id, :id)"),
                               {"id": fixture_id})
            connection.execute(text("UPDATE sessions SET outing_memo_id = :id WHERE id = :id"), {"id": fixture_id})
            connection.execute(text(
                "INSERT INTO dialogue_write_audit VALUES (:id, now(), 'create_outing', :id, '{}'::jsonb)"
            ), {"id": fixture_id})
        check("0007 审计列与 ORM 一致并约束动作枚举", (
            {column["name"] for column in inspector.get_columns("dialogue_write_audit")}
            == set(Base.metadata.tables["dialogue_write_audit"].columns.keys())
            and any(item["name"] == "ck_dialogue_write_audit_intent"
                    for item in inspector.get_check_constraints("dialogue_write_audit"))
        ))
        command.downgrade(alembic_config, "0006")
        with test_engine.connect() as connection:
            check("0007 降回 0006 只移除审计，保留经历和备忘归属",
                  not inspect(connection).has_table("dialogue_write_audit")
                  and connection.scalar(text("SELECT count(*) FROM outing_memos")) == 1
                  and legacy_snapshot(test_engine) == original)
        command.upgrade(alembic_config, "head")
        with test_engine.connect() as connection:
            check("0007 再升级创建空审计表", connection.scalar(text("SELECT count(*) FROM dialogue_write_audit")) == 0)
        command.downgrade(alembic_config, "0005")
        inspector = inspect(test_engine)
        with test_engine.connect() as connection:
            preserved_statuses = dict(connection.execute(text("SELECT id, identity_status FROM observations")).all())
        check("0006 回滚移除经历关系，保留 0005 原数据及身份",
              not set(OUTING_COLUMNS) & set(inspector.get_table_names())
              and "outing_memo_id" not in {column["name"] for column in inspector.get_columns("sessions")}
              and preserved_statuses == statuses and legacy_snapshot(test_engine) == original)
        command.upgrade(alembic_config, "head")
        with test_engine.connect() as connection:
            check("0006 再升级保持旧数据独立",
                  connection.scalar(text("SELECT count(*) FROM outings")) == 0
                  and connection.scalar(text("SELECT count(*) FROM sessions WHERE outing_memo_id IS NOT NULL")) == 0
                  and legacy_snapshot(test_engine) == original)

        command.downgrade(alembic_config, "0004")
        fields = {column["name"] for column in inspect(test_engine).get_columns("observations")}
        check("0005 回滚移除新增字段并保留所有旧字段与关系",
              not {"identity_status", "unresolved_species_id"} & fields
              and legacy_snapshot(test_engine) == original)
        command.upgrade(alembic_config, "0005")
        with test_engine.connect() as connection:
            restored_statuses = dict(connection.execute(text(
                "SELECT id, identity_status FROM observations"
            )).all())
        check("0005 再升级仍按旧物种 ID 保守分类",
              restored_statuses == statuses and legacy_snapshot(test_engine) == original)

        with test_engine.begin() as connection:
            connection.execute(text("UPDATE observations SET version = 3 WHERE id = :id"), {"id": fixture_id})
            connection.execute(text(
                "UPDATE sessions SET client_token = :id, confirmation_hash = 'fixture', "
                "confirmation_result = '{\"created\": []}'::jsonb WHERE id = :id"
            ), {"id": fixture_id})
        command.downgrade(alembic_config, "0003")
        inspector = inspect(test_engine)
        with test_engine.connect() as connection:
            preserved = connection.execute(text(
                "SELECT observations.raw_note, sessions.raw_text FROM observations "
                "JOIN sessions ON observations.session_id = sessions.id WHERE observations.id = :id"
            ), {"id": fixture_id}).one()
        check("0004 回退移除新增字段并保留旧数据和关联",
              "version" not in {col["name"] for col in inspector.get_columns("observations")}
              and not CONFIRMATION_COLUMNS & {col["name"] for col in inspector.get_columns("sessions")}
              and tuple(preserved) == ("旧观测", "旧批次原文"))
        command.upgrade(alembic_config, "0004")
        with test_engine.connect() as connection:
            version = connection.execute(
                text("SELECT version FROM observations WHERE id = :id"), {"id": fixture_id}
            ).scalar_one()
        check("0003 再升级到 0004 重新初始化版本", version == 1)

        command.downgrade(alembic_config, "base")
        inspector = inspect(test_engine)
        remaining = set(inspector.get_table_names())
        check("downgrade 删除全部业务表",
              not {"observations", "species", "sessions", "photos", "dialogue_write_audit", *OUTING_COLUMNS} & remaining,
              str(remaining))
        command.upgrade(alembic_config, "head")
        with test_engine.connect() as connection:
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            empty = connection.execute(text(
                "SELECT (SELECT count(*) FROM observations) + (SELECT count(*) FROM sessions) "
                "+ (SELECT count(*) FROM photos) + (SELECT count(*) FROM species) "
                "+ (SELECT count(*) FROM outings) + (SELECT count(*) FROM outing_memos) "
                "+ (SELECT count(*) FROM dialogue_write_audit)"
            )).scalar_one()
        check("空 schema 从 base 直接升级到 0007", revision == "0007" and empty == 0)
        test_engine.dispose()
    finally:
        if old_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old_url
        with admin_engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        admin_engine.dispose()

    print("=" * 72)
    print("v2 PostgreSQL migration 验证 — 临时 schema")
    print("=" * 72)
    passed = 0
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" <- {detail}" if not ok else ""))
        passed += ok
    print("-" * 72)
    print(f"通过 {passed}/{len(results)}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
