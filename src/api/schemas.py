from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Jira webhook payload (subset of fields we actually use)
# ---------------------------------------------------------------------------


class JiraUser(BaseModel):
    accountId: str
    displayName: str


class JiraIssueFields(BaseModel):
    summary: str
    description: Any | None = None   # ADF object or plain string
    labels: list[str] = Field(default_factory=list)
    issuetype: dict[str, Any] = Field(default_factory=dict)
    priority: dict[str, Any] | None = None
    assignee: JiraUser | None = None
    reporter: JiraUser | None = None

    # TODO: add custom fields relevant to your Jira project
    #       (e.g. story points, sprint, components).


class JiraIssue(BaseModel):
    id: str
    key: str
    fields: JiraIssueFields
    self: str = Field(alias="self")   # issue URL

    model_config = {"populate_by_name": True}


class JiraWebhookPayload(BaseModel):
    """
    Minimal model for Jira's issue:created / issue:updated webhook body.
    Full schema: https://developer.atlassian.com/server/jira/platform/webhooks/
    """

    webhookEvent: str                 # e.g. "jira:issue_created"
    issue: JiraIssue
    user: JiraUser | None = None      # actor who triggered the event
    changelog: dict[str, Any] | None = None

    # TODO: validate webhookEvent against an allowed set and reject unknown events.


# ---------------------------------------------------------------------------
# Internal / response models
# ---------------------------------------------------------------------------


class TicketClassification(BaseModel):
    ticket_key: str
    classification: str
    confidence: float
    reasoning: str
    routed_to_team: str
    routed_to_email: str


class WebhookResponse(BaseModel):
    status: str = "ok"
    result: TicketClassification | None = None
    message: str = ""
