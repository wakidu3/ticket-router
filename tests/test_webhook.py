"""
Tests for the /webhook/jira endpoint.

Classifier and EmailClient are always mocked — no LLM or SMTP calls.
"""

from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from fastapi.testclient import TestClient

from src.api.webhook import _adf_to_text, app
from src.routing.teams import CLASSIFICATION_TO_TEAM

client = TestClient(app)


# ---------------------------------------------------------------------------
# Sample payloads
# ---------------------------------------------------------------------------


def _issue(
    key: str = "PROJ-42",
    summary: str = "Login button does nothing on Safari",
    description=None,
    labels: list[str] | None = None,
) -> dict:
    return {
        "id": "10001",
        "key": key,
        "self": f"https://example.atlassian.net/rest/api/3/issue/10001",
        "fields": {
            "summary": summary,
            "description": description,
            "labels": labels or [],
            "issuetype": {"name": "Bug"},
            "priority": {"name": "High"},
            "reporter": {"accountId": "abc", "displayName": "Alice"},
        },
    }


BASIC_PAYLOAD = {
    "webhookEvent": "jira:issue_created",
    "issue": _issue(),
    "user": {"accountId": "abc123", "displayName": "Alice"},
}

# Realistic ADF description as Jira sends it.
ADF_DESCRIPTION = {
    "type": "doc",
    "version": 1,
    "content": [
        {
            "type": "paragraph",
            "content": [
                {"type": "text", "text": "Clicking the login button on "},
                {"type": "text", "text": "Safari iOS 17"},
                {"type": "text", "text": " does nothing."},
            ],
        },
        {
            "type": "paragraph",
            "content": [{"type": "text", "text": "Tested on iPhone 14 Pro."}],
        },
    ],
}

RICH_PAYLOAD = {
    "webhookEvent": "jira:issue_created",
    "issue": _issue(
        key="PROJ-77",
        summary="App crashes on launch after update",
        description=ADF_DESCRIPTION,
    ),
}


# ---------------------------------------------------------------------------
# Classifier / email mock factory
# ---------------------------------------------------------------------------


def _mock_graph(classification: str = "bug", confidence: float = 0.92, reasoning: str = "Broken."):
    g = MagicMock()
    g.ainvoke = AsyncMock(return_value={
        "classification": classification,
        "confidence": confidence,
        "reasoning": reasoning,
    })
    return g


def _mock_email():
    e = MagicMock()
    e.return_value.send_routing_notification = MagicMock()
    return e


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# ADF → text helper (unit tests, no HTTP)
# ---------------------------------------------------------------------------


def test_adf_to_text_extracts_paragraphs():
    text = _adf_to_text(ADF_DESCRIPTION)
    assert "Clicking the login button" in text
    assert "Safari iOS 17" in text
    assert "iPhone 14 Pro" in text


def test_adf_to_text_plain_string():
    assert _adf_to_text("hello") == "hello"


def test_adf_to_text_none():
    assert _adf_to_text(None) == ""


def test_adf_to_text_empty_doc():
    assert _adf_to_text({"type": "doc", "content": []}) == ""


# ---------------------------------------------------------------------------
# Webhook — happy path
# ---------------------------------------------------------------------------


@patch("src.api.webhook.classifier_graph", _mock_graph())
@patch("src.api.webhook.EmailClient", _mock_email())
def test_webhook_returns_200_with_classification():
    r = client.post("/webhook/jira", json=BASIC_PAYLOAD)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    result = body["result"]
    assert result["ticket_key"] == "PROJ-42"
    assert result["classification"] == "bug"
    assert result["routed_to_email"] == CLASSIFICATION_TO_TEAM["bug"].email
    assert result["routed_to_team"] == CLASSIFICATION_TO_TEAM["bug"].name
    assert isinstance(result["confidence"], float)


@patch("src.api.webhook.classifier_graph", _mock_graph("feature", 0.85, "New thing."))
@patch("src.api.webhook.EmailClient", _mock_email())
def test_webhook_feature_routes_to_product():
    r = client.post("/webhook/jira", json=BASIC_PAYLOAD)
    assert r.status_code == 200
    result = r.json()["result"]
    assert result["classification"] == "feature"
    assert result["routed_to_email"] == CLASSIFICATION_TO_TEAM["feature"].email


@patch("src.api.webhook.classifier_graph", _mock_graph("question"))
@patch("src.api.webhook.EmailClient", _mock_email())
def test_webhook_question_routes_to_support():
    r = client.post("/webhook/jira", json=BASIC_PAYLOAD)
    assert r.json()["result"]["routed_to_email"] == CLASSIFICATION_TO_TEAM["question"].email


@patch("src.api.webhook.classifier_graph", _mock_graph("duplicate"))
@patch("src.api.webhook.EmailClient", _mock_email())
def test_webhook_duplicate_routes_to_triage():
    r = client.post("/webhook/jira", json=BASIC_PAYLOAD)
    assert r.json()["result"]["routed_to_email"] == CLASSIFICATION_TO_TEAM["duplicate"].email


# ---------------------------------------------------------------------------
# Email call assertions
# ---------------------------------------------------------------------------


@patch("src.api.webhook.classifier_graph", _mock_graph("bug", 0.92, "Clearly broken."))
def test_webhook_calls_email_with_correct_args(monkeypatch):
    mock_instance = MagicMock()
    mock_cls = MagicMock(return_value=mock_instance)
    monkeypatch.setattr("src.api.webhook.EmailClient", mock_cls)

    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")

    r = client.post("/webhook/jira", json=BASIC_PAYLOAD)
    assert r.status_code == 200

    mock_instance.send_routing_notification.assert_called_once()
    kwargs = mock_instance.send_routing_notification.call_args.kwargs
    assert kwargs["to"] == CLASSIFICATION_TO_TEAM["bug"].email
    assert kwargs["ticket_key"] == "PROJ-42"
    assert kwargs["ticket_title"] == "Login button does nothing on Safari"
    assert kwargs["classification"] == "bug"
    assert kwargs["confidence"] == pytest.approx(0.92)
    assert kwargs["reasoning"] == "Clearly broken."
    assert "PROJ-42" in kwargs["jira_url"]
    assert kwargs["team_name"] == "Engineering"
    assert kwargs["subject_prefix"] == ""


@patch("src.api.webhook.classifier_graph", _mock_graph("duplicate", 0.98, "Already filed."))
def test_webhook_duplicate_passes_subject_prefix(monkeypatch):
    mock_instance = MagicMock()
    monkeypatch.setattr("src.api.webhook.EmailClient", MagicMock(return_value=mock_instance))

    client.post("/webhook/jira", json=BASIC_PAYLOAD)
    kwargs = mock_instance.send_routing_notification.call_args.kwargs
    assert kwargs["subject_prefix"] == "[DUPLICATE]"
    assert kwargs["to"] == CLASSIFICATION_TO_TEAM["duplicate"].email


# ---------------------------------------------------------------------------
# ADF description is extracted and forwarded to email
# ---------------------------------------------------------------------------


@patch("src.api.webhook.classifier_graph", _mock_graph("bug"))
def test_webhook_forwards_adf_description_as_text(monkeypatch):
    mock_instance = MagicMock()
    monkeypatch.setattr("src.api.webhook.EmailClient", MagicMock(return_value=mock_instance))

    client.post("/webhook/jira", json=RICH_PAYLOAD)
    kwargs = mock_instance.send_routing_notification.call_args.kwargs
    assert "Safari iOS 17" in kwargs["description"]
    assert "iPhone 14 Pro" in kwargs["description"]


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


def test_unhandled_event_is_skipped():
    payload = {**BASIC_PAYLOAD, "webhookEvent": "jira:issue_deleted"}
    r = client.post("/webhook/jira", json=payload)
    assert r.status_code == 200
    assert r.json()["status"] == "skipped"


def test_invalid_secret_is_rejected(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", "correct-secret")
    r = client.post(
        "/webhook/jira",
        json=BASIC_PAYLOAD,
        headers={"x-webhook-secret": "wrong"},
    )
    assert r.status_code == 401


def test_correct_secret_is_accepted(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", "correct-secret")
    with (
        patch("src.api.webhook.classifier_graph", _mock_graph()),
        patch("src.api.webhook.EmailClient", _mock_email()),
    ):
        r = client.post(
            "/webhook/jira",
            json=BASIC_PAYLOAD,
            headers={"x-webhook-secret": "correct-secret"},
        )
    assert r.status_code == 200


@patch("src.api.webhook.classifier_graph", _mock_graph())
def test_email_failure_does_not_fail_webhook(monkeypatch):
    mock_instance = MagicMock()
    mock_instance.send_routing_notification.side_effect = Exception("SMTP down")
    monkeypatch.setattr("src.api.webhook.EmailClient", MagicMock(return_value=mock_instance))

    r = client.post("/webhook/jira", json=BASIC_PAYLOAD)
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_malformed_payload_returns_422():
    r = client.post("/webhook/jira", json={"webhookEvent": "jira:issue_created"})
    assert r.status_code == 422


def test_issue_updated_event_is_also_processed():
    payload = {**BASIC_PAYLOAD, "webhookEvent": "jira:issue_updated"}
    with (
        patch("src.api.webhook.classifier_graph", _mock_graph()),
        patch("src.api.webhook.EmailClient", _mock_email()),
    ):
        r = client.post("/webhook/jira", json=payload)
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
