"""
FastAPI app — entry point.

Run locally:
    uvicorn src.api.webhook:app --reload
"""

from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import FastAPI, Header, HTTPException, status

from src.classifier.agent import classifier_graph
from src.integrations.email_client import EmailClient
from src.routing.rules import route_ticket

from .schemas import JiraWebhookPayload, TicketClassification, WebhookResponse

logger = logging.getLogger(__name__)

app = FastAPI(title="ticket-router", version="0.1.0")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _adf_to_text(node: Any) -> str:
    """
    Recursively extract plain text from an Atlassian Document Format node.
    Falls back to str() on raw strings, returns "" for unrecognised shapes.
    """
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "text":
        return node.get("text", "")

    block_types = {
        "paragraph", "heading", "blockquote", "codeBlock",
        "bulletList", "orderedList", "listItem", "rule",
    }
    parts: list[str] = []
    for child in node.get("content", []):
        part = _adf_to_text(child)
        if part:
            parts.append(part)

    sep = "\n" if node.get("type") in block_types else ""
    return sep.join(parts)


def _verify_webhook_secret(x_webhook_secret: str | None) -> None:
    expected = os.environ.get("WEBHOOK_SECRET", "")
    if expected and x_webhook_secret != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook secret",
        )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.post("/webhook/jira", response_model=WebhookResponse)
async def jira_webhook(
    payload: JiraWebhookPayload,
    x_webhook_secret: str | None = Header(default=None),
) -> WebhookResponse:
    _verify_webhook_secret(x_webhook_secret)

    if payload.webhookEvent not in {"jira:issue_created", "jira:issue_updated"}:
        return WebhookResponse(
            status="skipped",
            message=f"Event '{payload.webhookEvent}' is not handled",
        )

    issue = payload.issue
    ticket_title = issue.fields.summary
    description = _adf_to_text(issue.fields.description)

    logger.info("Processing %s (%s)", issue.key, payload.webhookEvent)

    # 1. Classify.
    classifier_result = await classifier_graph.ainvoke(
        {"ticket_title": ticket_title, "ticket_text": description}
    )
    classification: str = classifier_result["classification"]
    confidence: float = classifier_result.get("confidence", 0.0)
    reasoning: str = classifier_result.get("reasoning", "")

    # 2. Route.
    team = route_ticket(classification)
    logger.info("%s → class=%s (%.0f%%) → team=%s", issue.key, classification, confidence * 100, team.name)

    # 3. Email.
    jira_base = os.environ.get("JIRA_BASE_URL", "").rstrip("/")
    jira_url = f"{jira_base}/browse/{issue.key}"

    try:
        EmailClient().send_routing_notification(
            to=team.email,
            subject_prefix=team.subject_prefix,
            ticket_key=issue.key,
            ticket_title=ticket_title,
            classification=classification,
            confidence=confidence,
            reasoning=reasoning,
            description=description,
            jira_url=jira_url,
            team_name=team.name,
        )
    except Exception:
        logger.exception("Email failed for %s — continuing", issue.key)

    # 4. Respond.
    return WebhookResponse(
        status="ok",
        result=TicketClassification(
            ticket_key=issue.key,
            classification=classification,
            confidence=confidence,
            reasoning=reasoning,
            routed_to_team=team.name,
            routed_to_email=team.email,
        ),
    )


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
