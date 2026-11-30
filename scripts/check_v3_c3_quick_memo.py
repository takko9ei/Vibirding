#!/usr/bin/env python
"""Check the S-01 quick memo against the gold draft and confirmation results."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from db_test_support import temporary_schema
from vibirding.api.app import create_app
from vibirding.db.models import ObservationRow, PhotoRow, SessionRow
from vibirding.db.repository import SpeciesRepository
from vibirding.llm.mock import MockClient
from vibirding.schemas import ModelResponse, SpeciesCatalogEntry, SpeciesRecord, ToolCall
from vibirding.services.quick_memo import MEMO_SPLIT_TOOL
from vibirding.services.taxonomy import EbirdTaxonomyAdapter, TaxonomyService
from vibirding.tools.bird_id import BirdIdTool


S01 = """1129 登户 早8-12
一只伯劳一只鹗
很多白骨顶
三只花脸鸭
五只黑鸢
一只快速竖直扎进水里的鸟 看上去比较白
翅膀上（腹面）有斑点的猛禽，比较小
日本灰头鵐 5
黑脸噪鹛 3"""

GOLD = [
    ("伯劳", 1, "一只伯劳", []),
    ("鹗", 1, "一只鹗", []),
    ("白骨顶", None, "很多白骨顶", ["count_many"]),
    ("花脸鸭", 3, "三只花脸鸭", []),
    ("黑鸢", 5, "五只黑鸢", []),
    (None, 1, "一只快速竖直扎进水里的鸟 看上去比较白", []),
    (None, 1, "翅膀上（腹面）有斑点的猛禽，比较小", []),
    ("日本灰头鵐", 5, "日本灰头鵐 5", ["quick_memo_pending_review"]),
    ("黑脸噪鹛", 3, "黑脸噪鹛 3", []),
]
CATALOG_NAMES = ("伯劳", "鹗", "白骨顶", "花脸鸭", "黑鸢", "黑脸噪鹛", "灰头鵐")
TRIP = {
    "place": "登户", "obs_date": "2026-11-29", "time_of_day": "08:00–12:00",
    "timezone": "Asia/Tokyo", "reference_date": "2026-11-30",
}


def model_response(*items, **context):
    return ModelResponse(
        stop_reason="tool_use",
        tool_calls=[ToolCall(
            id="offline-memo", name=MEMO_SPLIT_TOOL["name"], input={
                **context,
                "observations": [{"species_label": label, "raw_note": raw} for label, raw in items],
            },
        )],
    )


def preview(client, text, media_ids=(), reference_date="2026-11-30"):
    request = {"mode": "quick_memo", "text": text, "media_ids": list(media_ids)}
    if reference_date is not None:
        request["reference_date"] = reference_date
    response = client.post("/api/parse", json=request)
    assert response.status_code == 200, response.text
    return response.json()


def assert_unparsed(result, raw, photos=()):
    assert result["memo_status"] == "unparsed"
    assert result["raw_text"] == raw
    assert result["draft_observations"] == []
    assert result["media_ids"] == list(photos)
    assert result["warnings"]


def sample_text(sample_dir):
    # The sample document appends fixture provenance below a Markdown divider.
    text = S01 if sample_dir is None else (sample_dir / "memo.txt").read_text(encoding="utf-8").split("\n\n---\n", 1)[0]
    assert text == S01
    return text


def sample_model():
    entries = [(label, raw) for label, _, raw, _ in GOLD]
    return MockClient([model_response(*entries)])


def assert_sample(result, catalog, media_ids=()):
    assert result["memo_status"] == "parsed" and result["trip"] == TRIP
    assert result["raw_text"] == S01 and result["media_ids"] == list(media_ids)
    assert result["unmatched_photos"] == [] and result["warnings"] == []
    drafts = result["draft_observations"]
    assert [(draft["species_label"], draft["count"], draft["raw_note"], draft["flags"]) for draft in drafts] == GOLD
    for draft in drafts:
        assert draft["species_id"] == catalog.get(draft["species_label"])
        assert draft["needs_confirmation"] == (draft["species_id"] is None or bool(draft["flags"]))
        assert draft["photo_ids"] == []
        assert all(draft[field] == TRIP[field] for field in ("place", "obs_date", "time_of_day"))


def check_sample(client, factory, catalog, sample_dir):
    text = sample_text(sample_dir)
    media_ids = []
    for index, name in enumerate(("photo1-shrike.jpg", "photo2-osprey.jpg"), start=1):
        photo = (sample_dir / name).read_bytes() if sample_dir else b"\xff\xd8\xff" + bytes([index])
        uploaded = client.post("/api/media", files={"photo": (name, photo, "image/jpeg")})
        assert uploaded.status_code == 201, uploaded.text
        media_ids.append(uploaded.json()["media_id"])

    with patch("vibirding.api.app.DeepSeekClient", return_value=sample_model()):
        invalid = client.post("/api/parse", json={
            "mode": "quick_memo", "text": text, "media_ids": [str(uuid4())],
        })
        assert invalid.status_code == 404
        result = preview(client, text, media_ids)
        assert_unparsed(preview(client, text + "\n", media_ids), text + "\n", media_ids)
    assert_sample(result, catalog, media_ids)
    drafts = result["draft_observations"]
    with factory() as session:
        assert session.scalars(select(ObservationRow)).all() == []
        assert session.scalars(select(SessionRow)).all() == []
        assert all(photo.session_id is None for photo in session.scalars(select(PhotoRow)))
    print("[PASS] S-01 出行与九条草稿逐项等价，照片仅作出行附件，预览零入库")

    request = {
        "text": result["raw_text"], "media_ids": result["media_ids"],
        "observations": drafts, "client_token": str(uuid4()), "confirmed": False,
    }
    assert client.post("/api/observations", json=request).status_code == 400
    with factory() as session:
        assert session.scalars(select(ObservationRow)).all() == []
        assert session.scalars(select(SessionRow)).all() == []
    request["confirmed"] = True
    first = client.post("/api/observations", json=request)
    replay = client.post("/api/observations", json=request)
    assert first.status_code == replay.status_code == 201 and replay.json() == first.json()
    assert len(first.json()["created"]) == 9 and first.json()["failed"] == []
    with factory() as session:
        saved, = session.scalars(select(SessionRow)).all()
        rows = session.scalars(select(ObservationRow).order_by(ObservationRow.sequence_no)).all()
        photos = session.scalars(select(PhotoRow)).all()
        assert saved.raw_text == S01
        assert [(row.species, row.count, row.raw_note, row.flags) for row in rows] == GOLD
        assert [row.identity_status for row in rows] == [
            "confirmed", "confirmed", "confirmed", "confirmed", "confirmed",
            "unmapped", "unmapped", "pending_review", "confirmed",
        ]
        assert {str(photo.id) for photo in photos} == set(media_ids)
        assert all(photo.observation_id is None and photo.session_id == saved.id for photo in photos)
    life_list = client.get("/api/life-list").json()
    assert life_list["species_count"] == 6
    group, = life_list["pending_review_groups"]
    assert group["species_label"] == "日本灰头鵐" and group["species_id"] is None
    print("[PASS] 显式确认与令牌重放、原文保留、D3 待复核、模糊量与附件持久化")

    pending_path = "/api/observations/" + first.json()["created"][7]["observation_id"]
    original = client.get(pending_path).json()
    edited = client.patch(pending_path, json={"version": original["version"], "behavior": "停在枝上"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["version"] == original["version"] + 1
    stale = client.patch(pending_path, json={"version": original["version"], "behavior": "飞行"})
    assert stale.status_code == 409
    assert edited.json() == client.get(pending_path).json()
    assert edited.json()["session"]["raw_text"] == S01
    assert client.get("/api/life-list").json()["pending_review_groups"][0]["species_label"] == "日本灰头鵐"
    print("[PASS] 确认后的编辑沿用版本锁，保留原文与待复核身份")


def check_degradation(factory, media_dir):
    raw = " \r\n1129 登戸 早8-12\r\n日本灰头鵐 5\r\n\r\n一只鹗\t "
    for response in (
        None,
        ModelResponse(text="unstructured", stop_reason="end_turn"),
        model_response(("日本灰头鵐", "日本灰头鵐 5")),
        model_response(("灰头鵐", "日本灰头鵐 5"), ("鹗", "一只鹗")),
        model_response(("家燕", "日本灰头鵐 5"), ("鹗", "一只鹗")),
    ):
        with patch("vibirding.api.app.DeepSeekClient", return_value=MockClient([response])):
            with TestClient(create_app(session_factory=factory, media_dir=media_dir)) as client:
                assert_unparsed(preview(client, raw), raw)
    with patch("vibirding.api.app.DeepSeekClient", side_effect=RuntimeError("model unavailable")):
        with TestClient(create_app(session_factory=factory, media_dir=media_dir)) as client:
            assert_unparsed(preview(client, raw), raw)
    with patch("vibirding.api.app.DeepSeekClient", return_value=MockClient([])):
        with TestClient(create_app(session_factory=factory, media_dir=media_dir)) as client:
            assert_unparsed(preview(client, raw), raw)
    print("[PASS] 模型、结构、漏段、截短或杜撰鸟名失败均逐字返回整段原文")


def check_rules(factory, media_dir):
    raw = (
        "0229 登戸 8:15至12\n约三只花脸鸭\n黑鸢 5+\n三五只黑脸噪鹛"
        "\n一只靠近水边的鸟\n几十只在岸边的鸟\n一些停在枝头的鸟"
        "\n三只左右停在枝头的鸟\n一只到两只在水里游的鸟"
    )
    entries = (
        ("花脸鸭", "约三只花脸鸭"), ("黑鸢", "黑鸢 5+"),
        ("黑脸噪鹛", "三五只黑脸噪鹛"), ("鸟", "一只靠近水边的鸟"), (None, "几十只在岸边的鸟"),
        (None, "一些停在枝头的鸟"), (None, "三只左右停在枝头的鸟"), (None, "一只到两只在水里游的鸟"),
    )
    prose = "昨天在登戸看到十只花脸鸭贴水飞"
    date_with_sighting = "昨天 白骨顶\n一只鹗"
    responses = [
        model_response(*entries),
        model_response(("花脸鸭", prose), date_text="昨天", place="登戸"),
        model_response(("白骨顶", "昨天 白骨顶"), ("鹗", "一只鹗"), date_text="昨天"),
    ]
    moment = datetime(2026, 11, 29, 15, 2, tzinfo=timezone.utc)
    with patch("vibirding.api.app.DeepSeekClient", return_value=MockClient(responses)):
        with TestClient(create_app(session_factory=factory, media_dir=media_dir)) as client:
            parsed = preview(client, raw, reference_date="2026-01-05")
            with patch("vibirding.services.quick_memo.datetime", wraps=datetime) as clock:
                clock.now.side_effect = lambda zone: moment.astimezone(zone)
                freeform = preview(client, prose, reference_date=None)
            inline = preview(client, date_with_sighting)
    assert parsed["trip"]["obs_date"] == "2024-02-29" and parsed["trip"]["place"] == "登户"
    assert parsed["trip"]["time_of_day"] == "08:15–12:00"
    assert [(row["count"], row["flags"]) for row in parsed["draft_observations"]] == [
        (None, ["count_unknown"]), (None, ["count_unknown"]), (None, ["count_unknown"]), (1, []),
        (None, ["count_unknown"]), (None, ["count_unknown"]), (None, ["count_unknown"]), (None, ["count_unknown"]),
    ]
    assert all(row["species_id"] is None for row in parsed["draft_observations"][3:])
    assert freeform["trip"]["obs_date"] == "2026-11-29"
    assert freeform["trip"]["reference_date"] == "2026-11-30"
    assert freeform["draft_observations"][0]["count"] == 10
    assert inline["trip"]["place"] is None and inline["trip"]["obs_date"] == "2026-11-29"
    assert [row["raw_note"] for row in inline["draft_observations"]] == date_with_sighting.splitlines()
    print("[PASS] 东京跨日锚点、闰日回推、地点别名、首行观测保留、自然句与模糊数量")


def catalog_entries():
    return [
        SpeciesCatalogEntry(
            taxonomy_source="ebird", taxonomy_key=f"fixture-{index}", canonical_chinese_name=name,
        ) for index, name in enumerate(CATALOG_NAMES, start=1)
    ]


def check_without_database(media_dir, sample_dir):
    # Only stub I/O. The public API, validation, and catalog name matching still run.
    factory = sessionmaker()
    records = [
        SpeciesRecord(id=UUID(int=index), **entry.model_dump())
        for index, entry in enumerate(catalog_entries(), start=1)
    ]
    catalog = {record.canonical_chinese_name: str(record.id) for record in records}
    with patch.object(SpeciesRepository, "list_all", return_value=records):
        with patch("vibirding.api.app.DeepSeekClient", return_value=sample_model()):
            with TestClient(create_app(session_factory=factory, media_dir=media_dir)) as client:
                assert_sample(preview(client, sample_text(sample_dir)), catalog)
        check_degradation(factory, media_dir)
        check_rules(factory, media_dir)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-dir", type=Path, help="Use the supplied S-01 memo and JPEGs")
    parser.add_argument("--offline-only", action="store_true", help="Check parsing without PostgreSQL")
    args = parser.parse_args()

    disabled = AssertionError("Real provider calls are forbidden in this check")
    with (
        TemporaryDirectory(prefix="vibirding-c3-media-") as directory,
        patch("vibirding.llm.deepseek_client.OpenAI", side_effect=disabled) as transport,
        patch.object(BirdIdTool, "identify", side_effect=disabled) as recognition,
        patch.object(EbirdTaxonomyAdapter, "fetch_entries", side_effect=disabled) as ebird,
    ):
        media_dir = Path(directory)
        if args.offline_only:
            check_without_database(media_dir, args.sample_dir)
        else:
            with temporary_schema("v3_c3_quick_memo") as factory:
                catalog = {
                    species.canonical_chinese_name: str(species.id)
                    for species in TaxonomyService(factory).import_entries(catalog_entries())
                }
                with TestClient(create_app(session_factory=factory, media_dir=media_dir)) as client:
                    check_sample(client, factory, catalog, args.sample_dir)
                check_degradation(factory, media_dir)
                check_rules(factory, media_dir)
        transport.assert_not_called()
        recognition.assert_not_called()
        ebird.assert_not_called()
    print("C3: 9/9 条金标准；真实 provider 调用 0")


if __name__ == "__main__":
    main()
