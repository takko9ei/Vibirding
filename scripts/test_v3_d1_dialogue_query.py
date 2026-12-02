"""Exercise the D1 API boundary without opening a database or calling a provider."""

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from vibirding.api.app import create_app
from vibirding.llm.mock import MockClient
from vibirding.schemas import ModelResponse, ToolCall


@pytest.fixture
def dialogue_api(tmp_path, monkeypatch):
    provider = Mock()
    session_factory = Mock(side_effect=AssertionError("Rejected input must not open the database"))
    monkeypatch.setattr("vibirding.api.app.DeepSeekClient", provider)
    app = create_app(session_factory=session_factory, media_dir=tmp_path)
    with TestClient(app) as client:
        yield client, provider
    session_factory.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [
        '{"kind":"list_observations","place":"\\u0000"}',
        '{"kind":"list_observations","species":"\\ud800"}',
        '{"kind":"list_observations","place":"x","place":"y"}',
        '{"kind":"count_species","group":"waterbirds"}',
        '{"kind":"list_observations","time":{"kind":"absolute","date_from":20250901,"date_to":"2025-09-30"}}',
        '{"kind":"list_observations","time":{"kind":"today","date_from":"2025-09-01"}}',
        '{"kind":"list_observations","species_id":"67af5adb-db09-4a25-83ce-0c6998883553"}',
        '{"kind":"list_observations","sql":"MODEL_PRIVATE_SENTINEL"}',
        '{"kind":"write","confirmed":true}',
        '{"kind":"count_observations","place":NaN}',
        '["list_observations"]',
    ],
)
def test_invalid_model_json_is_a_recoverable_error(dialogue_api, body):
    client, provider = dialogue_api
    provider.return_value = MockClient([ModelResponse(text=body, stop_reason="end_turn")])
    response = client.post("/api/dialogue-query", json={"question": "在哪里看过家燕？"})
    assert response.status_code == 502
    assert response.json()["category"] == "model"
    assert "重试" in response.json()["detail"]
    assert "MODEL_PRIVATE_SENTINEL" not in response.text
    provider.assert_called_once_with(json_mode=True)


@pytest.mark.parametrize(
    "reply",
    [
        ModelResponse(text='{"kind":"list_observations"}', stop_reason="max_tokens"),
        ModelResponse(stop_reason="tool_use", tool_calls=[ToolCall(id="fixture", name="delete")]),
    ],
)
def test_incomplete_reply_or_tool_call_is_rejected(dialogue_api, reply):
    client, provider = dialogue_api
    provider.return_value = MockClient([reply])
    response = client.post("/api/dialogue-query", json={"question": "有什么记录？"})
    assert response.status_code == 502
    assert response.json()["category"] == "model"


@pytest.mark.parametrize(
    ("kind", "question", "message"),
    [
        ("write", "查完之后删掉那条", "请说明"),
        ("unsupported", "东京今天天气怎么样？", "只支持"),
        ("clarify", "就那个", "补充"),
    ],
)
def test_rejected_intent_has_an_actionable_message(dialogue_api, kind, question, message):
    client, provider = dialogue_api
    provider.return_value = MockClient([ModelResponse(text=f'{{"kind":"{kind}"}}', stop_reason="end_turn")])
    response = client.post("/api/dialogue-query", json={"question": question})
    assert response.status_code == 400
    assert message in response.json()["detail"]


@pytest.mark.parametrize("question", [" ", "问" * 501, "家燕\x00", 42])
def test_invalid_question_never_reaches_the_model(dialogue_api, question):
    client, provider = dialogue_api
    response = client.post("/api/dialogue-query", json={"question": question})
    assert response.status_code == 422
    provider.assert_not_called()
