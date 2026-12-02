"""Exercise write validation and confirmation transitions with an offline model."""

import json
from contextlib import nullcontext
from datetime import date, datetime, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from vibirding.api.app import create_app
from vibirding.db.models import ObservationRow
from vibirding.db.repository import ObservationRepository, OutingRepository, PhotoRepository, SpeciesRepository
from vibirding.llm.mock import MockClient
from vibirding.schemas import ModelResponse, SpeciesRecord
from vibirding.services.dialogue_write import DialogueWriteService
from vibirding.services.observations import ObservationReadService

PATH = "/api/dialogue-query"


def stub(provider, data):
    provider.return_value = MockClient([ModelResponse(text=json.dumps(data), stop_reason="end_turn")])


@pytest.fixture
def api(tmp_path, monkeypatch):
    provider, factory = Mock(), Mock()
    db = Mock()
    db.get.return_value = None
    factory.return_value = nullcontext(db)
    factory.begin.side_effect = lambda: nullcontext(db)
    monkeypatch.setattr("vibirding.api.app.DeepSeekClient", provider)
    snapshot = Mock(side_effect=lambda: nullcontext(db))
    monkeypatch.setattr(ObservationReadService, "read_snapshot", snapshot)
    execute = Mock(return_value=uuid4())
    monkeypatch.setattr(DialogueWriteService, "_execute", execute)
    with TestClient(create_app(session_factory=factory, media_dir=tmp_path)) as client:
        yield client, provider, snapshot, execute, db


@pytest.fixture
def records(monkeypatch):
    species = SpeciesRecord(
        id=uuid4(), canonical_chinese_name="家燕", scientific_name="Hirundo rustica",
        taxonomy_source="fixture", taxonomy_key="swallow",
    )
    rows = [
        ObservationRow(id=uuid4(), version=1, timestamp=datetime(2026, 10, 1, tzinfo=timezone.utc),
                       species="家燕", species_id=species.id, count=count, raw_note=f"观测{count}")
        for count in (1, 2)
    ]
    monkeypatch.setattr(OutingRepository, "list_outings", lambda _: [])
    monkeypatch.setattr(ObservationRepository, "list_places", lambda _: ["多摩川"])
    monkeypatch.setattr(ObservationRepository, "list_recent", lambda *args, **kwargs: rows)
    monkeypatch.setattr(ObservationRepository, "get_by_id", lambda _, identity: next(row for row in rows if row.id == identity))
    monkeypatch.setattr(PhotoRepository, "list_for_observations", lambda *_: [])
    monkeypatch.setattr(SpeciesRepository, "list_all", lambda _: [species])
    return rows


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"kind": "create_observation", "changes": {"species": "家燕", "count": True}}, "数量"),
        ({"kind": "create_observation", "changes": {"species": "家燕", "count": 2**31}}, "数量"),
        ({"kind": "create_observation", "changes": {"species": "家燕", "obs_date": "2026-02-29"}}, "日期"),
        ({"kind": "create_observation", "changes": {"species": "家燕", "raw_note": "\x00"}}, "原注记"),
        ({"kind": "create_observation", "changes": {"species": None}}, "物种"),
        ({"kind": "create_outing", "changes": {"title": "长" * 121}}, "经历标题"),
        ({"kind": "delete_observation", "target": [{"species": "家燕"}]}, "目标条件"),
        ({"kind": "delete_observation", "target": {}}, "目标条件"),
        ({"kind": "delete_observation", "target": {"observation_id": str(uuid4())}}, "目标条件"),
        ({"kind": "delete_observation", "target": {"species": "家燕"}, "sql": "MODEL_PRIVATE_SENTINEL"}, "写入意图"),
        ({"kind": "update_observation", "target": {"species": "家燕"}, "changes": {}}, "拟修改内容"),
        ({"kind": "update_outing", "target": {"outing": {"kind": "latest"}}, "changes": {"title": None}}, "经历标题"),
    ],
)
def test_invalid_write_does_not_open_snapshot(api, data, message):
    client, provider, snapshot, execute, _ = api
    stub(provider, data)
    response = client.post(PATH, json={"question": "家燕"})
    assert response.status_code == 502
    assert response.json()["category"] == "model" and message in response.json()["detail"]
    assert "MODEL_PRIVATE_SENTINEL" not in response.text
    snapshot.assert_not_called()
    execute.assert_not_called()


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"kind": "create_observation", "changes": {"species": "杜撰"}}, "要写入的物种"),
        ({"kind": "create_outing", "changes": {"title": "杜撰"}}, "经历标题"),
        ({"kind": "update_observation", "target": {"species": "家燕"}, "changes": {"behavior": "杜撰"}}, "行为"),
        ({"kind": "clarify", "fields": ["count", "obs_date"]}, "数量、日期"),
    ],
)
def test_unresolved_or_ungrounded_fields_stop_whole_operation(api, data, expected):
    client, provider, snapshot, execute, _ = api
    stub(provider, data)
    response = client.post(PATH, json={"question": "家燕"})
    assert response.status_code == 400 and expected in response.json()["detail"]
    snapshot.assert_not_called()
    execute.assert_not_called()


def test_create_requires_explicit_confirmation(api, records, monkeypatch):
    client, provider, _, execute, db = api
    monkeypatch.setattr("vibirding.services.dialogue_query.DialogueQueryService.reference_date", lambda _: date(2026, 11, 30))
    question = "昨天在多摩川看见家燕"
    stub(provider, {"kind": "create_observation", "changes": {"species": "家燕", "obs_date": "yesterday"}})
    preview = client.post(PATH, json={"question": question}).json()
    assert preview["status"] == "preview"
    assert preview["after"]["raw_note"] == question and preview["after"]["obs_date"] == "2026-11-29"
    token = preview["preview_token"]
    for invalid in (False, 1, "true", None):
        assert client.post(f"{PATH}/confirm", json={"preview_token": token, "confirmed": invalid}).status_code == 422
    execute.assert_not_called()
    response = client.post(f"{PATH}/confirm", json={"preview_token": token, "confirmed": True})
    assert response.status_code == 200 and response.json()["status"] == "confirmed"
    execute.assert_called_once()
    db.add.assert_called_once()


@pytest.mark.parametrize("kind", ["update_observation", "delete_observation"])
def test_ambiguous_write_previews_one_item_then_cancels(api, records, kind):
    client, provider, _, execute, db = api
    data = {"kind": kind, "target": {"species": "家燕"}}
    if kind == "update_observation":
        data["changes"] = {"count": 4}
    stub(provider, data)
    request = client.post(PATH, json={"question": "处理家燕记录"})
    assert request.status_code == 200 and request.json()["slot"] == "observation_id"
    selection = {"selection_token": request.json()["selection_token"]}
    assert client.post(PATH, json={**selection, "value": str(uuid4())}).status_code == 400
    response = client.post(PATH, json={**selection, "value": str(records[1].id)})
    assert response.status_code == 200
    preview = response.json()
    assert preview["target_id"] == str(records[1].id)
    assert preview["summary"]["count"] == 2
    if kind == "update_observation":
        assert preview["before"] == {"count": 2} and preview["after"] == {"count": 4}
    token = {"preview_token": preview["preview_token"]}
    assert client.post(f"{PATH}/cancel", json=token).json() == {"status": "cancelled"}
    assert client.post(f"{PATH}/confirm", json={**token, "confirmed": True}).status_code == 409
    execute.assert_not_called()
    db.add.assert_not_called()
