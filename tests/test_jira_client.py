"""
Tests for JiraClient.get_ticket().

The httpx.AsyncClient is injected via JiraClient(http_client=...) so no
real network calls are made.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.integrations.jira_client import (
    Comment,
    JiraAuthError,
    JiraClient,
    JiraRateLimitError,
    JiraTicketNotFoundError,
    TicketDetails,
    _adf_to_text,
)


# ---------------------------------------------------------------------------
# Mock helpers
# ---------------------------------------------------------------------------


def _mock_response(status: int, body: dict) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status
    resp.json.return_value = body
    if status >= 400:
        resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            "error", request=MagicMock(), response=resp
        )
    else:
        resp.raise_for_status = MagicMock()
    return resp


def _mock_http(url_map: dict[str, tuple[int, dict]]) -> MagicMock:
    """
    Return a mock AsyncClient whose .get() dispatches on URL.
    url_map keys are matched by substring (order matters for duplicates).
    """
    async def _get(url: str, **kwargs):
        for pattern, (code, body) in url_map.items():
            if pattern in url:
                return _mock_response(code, body)
        raise ValueError(f"Unexpected URL in test: {url}")

    client = MagicMock()
    client.get = _get
    return client


# ---------------------------------------------------------------------------
# Sample Jira API fixtures
# ---------------------------------------------------------------------------

_ADF_PARAGRAPH = lambda text: {
    "type": "doc",
    "version": 1,
    "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": text}]}
    ],
}

ISSUE_RESPONSE = {
    "id": "10042",
    "key": "PROJ-42",
    "self": "https://acme.atlassian.net/rest/api/3/issue/10042",
    "fields": {
        "summary": "Login button broken on Safari",
        "description": _ADF_PARAGRAPH("Tapping login on Safari iOS 17 does nothing."),
        "status": {"name": "Open"},
        "priority": {"name": "High"},
        "issuetype": {"name": "Bug"},
        "assignee": {"displayName": "Bob Smith"},
        "reporter": {"displayName": "Alice Jones"},
        "labels": ["auth", "safari"],
        "created": "2024-01-15T10:00:00.000+0000",
        "updated": "2024-01-16T09:30:00.000+0000",
        "customfield_10006": _ADF_PARAGRAPH(
            "Given I am on the login page, when I click login, then I am redirected."
        ),
    },
}

COMMENTS_RESPONSE = {
    "total": 2,
    "maxResults": 100,
    "startAt": 0,
    "comments": [
        {
            "id": "c1",
            "author": {"displayName": "Dev User"},
            "body": _ADF_PARAGRAPH("Reproduced on Chrome too."),
            "created": "2024-01-15T11:00:00.000+0000",
            "updated": "2024-01-15T11:00:00.000+0000",
        },
        {
            "id": "c2",
            "author": {"displayName": "QA User"},
            "body": _ADF_PARAGRAPH("Also filed as PROJ-43."),
            "created": "2024-01-15T12:00:00.000+0000",
            "updated": "2024-01-15T12:00:00.000+0000",
        },
    ],
}

EMPTY_COMMENTS = {"total": 0, "maxResults": 100, "startAt": 0, "comments": []}


def _client_for(issue=ISSUE_RESPONSE, comments=COMMENTS_RESPONSE) -> JiraClient:
    http = _mock_http({
        "/comment": (200, comments),
        "/issue/": (200, issue),
    })
    return JiraClient(http_client=http)


# ---------------------------------------------------------------------------
# _adf_to_text unit tests (pure function, no I/O)
# ---------------------------------------------------------------------------


def test_adf_to_text_simple_paragraph():
    node = _ADF_PARAGRAPH("Hello world")
    assert "Hello world" in _adf_to_text(node)


def test_adf_to_text_nested_content():
    node = {
        "type": "doc",
        "version": 1,
        "content": [
            {"type": "paragraph", "content": [
                {"type": "text", "text": "First. "},
                {"type": "text", "text": "Second."},
            ]},
            {"type": "paragraph", "content": [
                {"type": "text", "text": "Third."},
            ]},
        ],
    }
    text = _adf_to_text(node)
    assert "First." in text
    assert "Third." in text


def test_adf_to_text_plain_string():
    assert _adf_to_text("raw string") == "raw string"


def test_adf_to_text_none_returns_empty():
    assert _adf_to_text(None) == ""


def test_adf_to_text_empty_doc():
    assert _adf_to_text({"type": "doc", "content": []}) == ""


def test_adf_to_text_handles_non_dict():
    assert _adf_to_text(42) == ""
    assert _adf_to_text([]) == ""


# ---------------------------------------------------------------------------
# get_ticket — happy path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_ticket_returns_ticket_details(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "user@example.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "token123")

    ticket = await _client_for().get_ticket("PROJ-42")

    assert isinstance(ticket, TicketDetails)
    assert ticket.key == "PROJ-42"


@pytest.mark.asyncio
async def test_get_ticket_summary(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "user@example.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "token123")

    ticket = await _client_for().get_ticket("PROJ-42")
    assert ticket.summary == "Login button broken on Safari"


@pytest.mark.asyncio
async def test_get_ticket_description_text_extracted(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for().get_ticket("PROJ-42")
    assert "Safari iOS 17" in ticket.description_text


@pytest.mark.asyncio
async def test_get_ticket_status_priority_type(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for().get_ticket("PROJ-42")
    assert ticket.status == "Open"
    assert ticket.priority == "High"
    assert ticket.issue_type == "Bug"


@pytest.mark.asyncio
async def test_get_ticket_assignee_and_reporter(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for().get_ticket("PROJ-42")
    assert ticket.assignee == "Bob Smith"
    assert ticket.reporter == "Alice Jones"


@pytest.mark.asyncio
async def test_get_ticket_labels(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for().get_ticket("PROJ-42")
    assert "auth" in ticket.labels
    assert "safari" in ticket.labels


@pytest.mark.asyncio
async def test_get_ticket_url_format(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for().get_ticket("PROJ-42")
    assert ticket.url == "https://acme.atlassian.net/browse/PROJ-42"


@pytest.mark.asyncio
async def test_get_ticket_timestamps(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for().get_ticket("PROJ-42")
    assert "2024-01-15" in ticket.created
    assert "2024-01-16" in ticket.updated


# ---------------------------------------------------------------------------
# get_ticket — comments
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_ticket_comment_count(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for().get_ticket("PROJ-42")
    assert len(ticket.comments) == 2


@pytest.mark.asyncio
async def test_get_ticket_comment_body_extracted(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for().get_ticket("PROJ-42")
    assert any("Reproduced on Chrome" in c.body_text for c in ticket.comments)


@pytest.mark.asyncio
async def test_get_ticket_comment_author(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for().get_ticket("PROJ-42")
    authors = {c.author for c in ticket.comments}
    assert "Dev User" in authors
    assert "QA User" in authors


@pytest.mark.asyncio
async def test_get_ticket_no_comments(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for(comments=EMPTY_COMMENTS).get_ticket("PROJ-42")
    assert ticket.comments == []


# ---------------------------------------------------------------------------
# get_ticket — acceptance criteria
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_ticket_acceptance_criteria_extracted(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    ticket = await _client_for().get_ticket("PROJ-42")
    assert ticket.acceptance_criteria is not None
    assert "login page" in ticket.acceptance_criteria


@pytest.mark.asyncio
async def test_get_ticket_acceptance_criteria_none_when_field_missing(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    issue = {**ISSUE_RESPONSE, "fields": {**ISSUE_RESPONSE["fields"], "customfield_10006": None}}
    ticket = await _client_for(issue=issue).get_ticket("PROJ-42")
    assert ticket.acceptance_criteria is None


@pytest.mark.asyncio
async def test_get_ticket_custom_ac_field(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")
    monkeypatch.setenv("JIRA_AC_FIELD", "customfield_99999")

    issue_with_custom_field = {
        **ISSUE_RESPONSE,
        "fields": {
            **ISSUE_RESPONSE["fields"],
            "customfield_10006": None,
            "customfield_99999": _ADF_PARAGRAPH("Custom AC field content."),
        },
    }
    ticket = await _client_for(issue=issue_with_custom_field).get_ticket("PROJ-42")
    assert ticket.acceptance_criteria is not None
    assert "Custom AC field content" in ticket.acceptance_criteria


# ---------------------------------------------------------------------------
# get_ticket — null/missing fields
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_ticket_null_assignee(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    issue = {**ISSUE_RESPONSE, "fields": {**ISSUE_RESPONSE["fields"], "assignee": None}}
    ticket = await _client_for(issue=issue).get_ticket("PROJ-42")
    assert ticket.assignee is None


@pytest.mark.asyncio
async def test_get_ticket_null_description(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    issue = {**ISSUE_RESPONSE, "fields": {**ISSUE_RESPONSE["fields"], "description": None}}
    ticket = await _client_for(issue=issue).get_ticket("PROJ-42")
    assert ticket.description_text == ""


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_ticket_404_raises_not_found(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    http = _mock_http({
        "/comment": (200, EMPTY_COMMENTS),
        "/issue/": (404, {"errorMessages": ["Issue does not exist"]}),
    })
    with pytest.raises(JiraTicketNotFoundError):
        await JiraClient(http_client=http).get_ticket("PROJ-999")


@pytest.mark.asyncio
async def test_get_ticket_401_raises_auth_error(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "bad-token")

    http = _mock_http({
        "/comment": (200, EMPTY_COMMENTS),
        "/issue/": (401, {"errorMessages": ["You are not authenticated"]}),
    })
    with pytest.raises(JiraAuthError):
        await JiraClient(http_client=http).get_ticket("PROJ-42")


@pytest.mark.asyncio
async def test_get_ticket_403_raises_auth_error(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    http = _mock_http({
        "/comment": (200, EMPTY_COMMENTS),
        "/issue/": (403, {"errorMessages": ["Forbidden"]}),
    })
    with pytest.raises(JiraAuthError):
        await JiraClient(http_client=http).get_ticket("PROJ-42")


@pytest.mark.asyncio
async def test_get_ticket_429_raises_rate_limit(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    http = _mock_http({
        "/comment": (200, EMPTY_COMMENTS),
        "/issue/": (429, {}),
    })
    with pytest.raises(JiraRateLimitError):
        await JiraClient(http_client=http).get_ticket("PROJ-42")


# ---------------------------------------------------------------------------
# add_comment
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_add_comment_posts_adf_body(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "x@x.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    posted = {}

    async def _post(url, json=None, **kw):
        posted["url"] = url
        posted["body"] = json
        return _mock_response(201, {"id": "new-comment"})

    http = MagicMock()
    http.post = _post
    client = JiraClient(http_client=http)

    result = await client.add_comment("PROJ-42", "Routing confirmed to Backend.")

    assert "PROJ-42" in posted["url"]
    assert posted["body"]["body"]["type"] == "doc"
    content_text = posted["body"]["body"]["content"][0]["content"][0]["text"]
    assert "Routing confirmed to Backend." in content_text
