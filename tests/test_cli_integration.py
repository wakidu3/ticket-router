"""
Integration test for src.cli — exercises the full pipeline
(fetch → classify → route → email) with mocked Jira, LLM, and SMTP.
No real network or API calls are made.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

from src.cli import run
from src.integrations.jira_client import TicketDetails
from src.routing.teams import CLASSIFICATION_TO_TEAM

_TICKET = TicketDetails(
    key="TR-1",
    url="https://wakidu3.atlassian.net/browse/TR-1",
    summary="Login page crashes with special characters in password",
    description_text="Users report 500 errors when special chars like @ are used.",
    status="Open",
    priority="High",
    issue_type="Bug",
    assignee=None,
    reporter="Alice",
    labels=["authentication", "regression"],
)

_ENV = {
    "SMTP_HOST": "smtp.gmail.com",
    "SMTP_USER": "test@example.com",
    "SMTP_PASS": "secret",
    "SMTP_FROM": "router@example.com",
    "JIRA_BASE_URL": "https://wakidu3.atlassian.net",
    "JIRA_EMAIL": "test@example.com",
    "JIRA_API_TOKEN": "token",
}


def _mock_llm(classification: str, confidence: float, reasoning: str) -> MagicMock:
    classify_resp = MagicMock()
    classify_resp.content = json.dumps({"classification": classification, "confidence": confidence})
    explain_resp = MagicMock()
    explain_resp.content = reasoning
    model = MagicMock()
    model.invoke.side_effect = [classify_resp, explain_resp]
    return model


async def test_full_pipeline_bug_routes_to_engineering():
    mock_smtp_server = MagicMock()
    with (
        patch.dict("os.environ", _ENV),
        patch("src.integrations.jira_client.JiraClient.get_ticket", new=AsyncMock(return_value=_TICKET)),
        patch("src.classifier.agent._model_factory", return_value=_mock_llm("bug", 0.95, "Clear defect.")),
        patch("smtplib.SMTP_SSL") as mock_smtp_cls,
    ):
        mock_smtp_cls.return_value.__enter__ = MagicMock(return_value=mock_smtp_server)
        mock_smtp_cls.return_value.__exit__ = MagicMock(return_value=False)
        exit_code = await run("TR-1")

    assert exit_code == 0
    mock_smtp_server.login.assert_called_once_with("test@example.com", "secret")
    mock_smtp_server.send_message.assert_called_once()


async def test_full_pipeline_question_routes_to_support():
    mock_smtp_server = MagicMock()
    with (
        patch.dict("os.environ", _ENV),
        patch("src.integrations.jira_client.JiraClient.get_ticket", new=AsyncMock(return_value=_TICKET)),
        patch("src.classifier.agent._model_factory", return_value=_mock_llm("question", 0.80, "User needs help.")),
        patch("smtplib.SMTP_SSL") as mock_smtp_cls,
    ):
        mock_smtp_cls.return_value.__enter__ = MagicMock(return_value=mock_smtp_server)
        mock_smtp_cls.return_value.__exit__ = MagicMock(return_value=False)
        exit_code = await run("TR-1")

    assert exit_code == 0
    sent_msg = mock_smtp_server.send_message.call_args[0][0]
    assert CLASSIFICATION_TO_TEAM["question"].email in sent_msg["To"]


async def test_jira_error_returns_exit_code_2():
    from src.integrations.jira_client import JiraTicketNotFoundError

    with (
        patch.dict("os.environ", _ENV),
        patch(
            "src.integrations.jira_client.JiraClient.get_ticket",
            new=AsyncMock(side_effect=JiraTicketNotFoundError("TR-999 not found")),
        ),
    ):
        exit_code = await run("TR-999")

    assert exit_code == 2


async def test_email_failure_does_not_crash_pipeline():
    with (
        patch.dict("os.environ", _ENV),
        patch("src.integrations.jira_client.JiraClient.get_ticket", new=AsyncMock(return_value=_TICKET)),
        patch("src.classifier.agent._model_factory", return_value=_mock_llm("bug", 0.90, "Defect.")),
        patch("smtplib.SMTP_SSL", side_effect=OSError("connection refused")),
        patch("smtplib.SMTP", side_effect=OSError("connection refused")),
    ):
        exit_code = await run("TR-1")

    assert exit_code == 0
