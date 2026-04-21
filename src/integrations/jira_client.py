"""
Jira REST API v3 client.

Env vars:
  JIRA_BASE_URL   — e.g. https://your-org.atlassian.net
  JIRA_EMAIL      — Atlassian account email
  JIRA_API_TOKEN  — API token (https://id.atlassian.com/manage-profile/security/api-tokens)
  JIRA_AC_FIELD   — custom field key for Acceptance Criteria (default: customfield_10006)

Docs: https://developer.atlassian.com/cloud/jira/platform/rest/v3/
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from base64 import b64encode
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx
from dotenv import load_dotenv

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class JiraError(Exception):
    """Base Jira client error."""


class JiraAuthError(JiraError):
    """401 or 403 — bad credentials or insufficient permissions."""


class JiraTicketNotFoundError(JiraError):
    """404 — the ticket key does not exist in this project."""


class JiraRateLimitError(JiraError):
    """429 — Jira rate-limit hit; back off and retry."""


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class Comment:
    id: str
    author: str
    body_text: str
    created: str
    updated: str


@dataclass
class TicketDetails:
    key: str
    url: str
    summary: str
    description_text: str
    status: str
    priority: str | None
    issue_type: str
    assignee: str | None
    reporter: str | None
    labels: list[str] = field(default_factory=list)
    comments: list[Comment] = field(default_factory=list)
    acceptance_criteria: str | None = None
    created: str = ""
    updated: str = ""


# ---------------------------------------------------------------------------
# ADF → plain text
# ---------------------------------------------------------------------------


def _adf_to_text(node: Any) -> str:
    """Recursively extract plain text from an Atlassian Document Format node."""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "text":
        return node.get("text", "")
    _BLOCK = {
        "paragraph", "heading", "blockquote", "codeBlock",
        "bulletList", "orderedList", "listItem", "rule",
    }
    parts = [_adf_to_text(child) for child in node.get("content", [])]
    sep = "\n" if node.get("type") in _BLOCK else ""
    return sep.join(p for p in parts if p)


# ---------------------------------------------------------------------------
# Internal HTTP helpers
# ---------------------------------------------------------------------------


def _auth_header() -> str:
    email = os.environ["JIRA_EMAIL"]
    token = os.environ["JIRA_API_TOKEN"]
    return "Basic " + b64encode(f"{email}:{token}".encode()).decode()


def _base_url() -> str:
    return os.environ["JIRA_BASE_URL"].rstrip("/")


def _ssl_verify() -> bool | str:
    """
    Return the httpx `verify` value based on env vars.
    Priority:
      1. JIRA_SSL_VERIFY=false  → disable (corporate proxy without CA export)
      2. REQUESTS_CA_BUNDLE / SSL_CERT_FILE → path to corporate CA bundle
      3. default True (use certifi)
    """
    if os.environ.get("JIRA_SSL_VERIFY", "").lower() == "false":
        logger.warning("SSL verification disabled (JIRA_SSL_VERIFY=false)")
        return False
    ca_bundle = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("SSL_CERT_FILE")
    if ca_bundle:
        logger.debug("Using CA bundle: %s", ca_bundle)
        return ca_bundle
    return True


def _raise_for_status(response: httpx.Response, context: str = "") -> None:
    """Map Jira HTTP errors to typed exceptions."""
    suffix = f" ({context})" if context else ""
    code = response.status_code
    if code == 401:
        raise JiraAuthError(f"Authentication failed{suffix}")
    if code == 403:
        raise JiraAuthError(f"Permission denied{suffix}")
    if code == 404:
        raise JiraTicketNotFoundError(f"Issue not found{suffix}")
    if code == 429:
        raise JiraRateLimitError(f"Rate limited by Jira{suffix}")
    response.raise_for_status()


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class JiraClient:
    """
    Async Jira REST API v3 client.

    Inject a custom ``httpx.AsyncClient`` in tests to avoid real HTTP calls::

        mock = AsyncMock(); client = JiraClient(http_client=mock)
    """

    def __init__(self, http_client: httpx.AsyncClient | None = None) -> None:
        self._http = http_client or httpx.AsyncClient(
            headers={
                "Authorization": _auth_header(),
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            timeout=15.0,
            verify=_ssl_verify(),
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def get_ticket(self, ticket_key: str) -> TicketDetails:
        """
        Fetch full ticket details: fields + all comments + acceptance criteria.

        Makes two parallel requests (issue fields, comments) and merges them.
        If there are more than 100 comments a warning is logged; only the first
        100 are returned.
        """
        base = _base_url()
        ac_field = os.environ.get("JIRA_AC_FIELD", "customfield_10006")
        fields_param = ",".join([
            "summary", "description", "status", "priority", "issuetype",
            "assignee", "reporter", "labels", "created", "updated", ac_field,
        ])

        issue_data, comments_data = await asyncio.gather(
            self._get(
                f"{base}/rest/api/3/issue/{ticket_key}",
                fields=fields_param,
            ),
            self._get(
                f"{base}/rest/api/3/issue/{ticket_key}/comment",
                maxResults=100,
                orderBy="created",
            ),
        )

        return self._parse_ticket(
            ticket_key=ticket_key,
            base_url=base,
            ac_field=ac_field,
            issue=issue_data,
            comments_response=comments_data,
        )

    async def add_comment(self, ticket_key: str, text: str) -> dict[str, Any]:
        """Post a plain-text comment (wrapped in ADF) to a ticket."""
        url = f"{_base_url()}/rest/api/3/issue/{ticket_key}/comment"
        payload = {
            "body": {
                "type": "doc",
                "version": 1,
                "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": text}]}
                ],
            }
        }
        response = await self._http.post(url, json=payload)
        _raise_for_status(response, f"add_comment:{ticket_key}")
        return response.json()

    async def close(self) -> None:
        await self._http.aclose()

    # Support async context manager
    async def __aenter__(self) -> JiraClient:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _get(self, url: str, **params: Any) -> dict[str, Any]:
        response = await self._http.get(url, params=params)
        _raise_for_status(response, url)
        return response.json()

    def _parse_ticket(
        self,
        *,
        ticket_key: str,
        base_url: str,
        ac_field: str,
        issue: dict[str, Any],
        comments_response: dict[str, Any],
    ) -> TicketDetails:
        f = issue.get("fields", {})

        def _display_name(obj: Any) -> str | None:
            return obj.get("displayName") if isinstance(obj, dict) else None

        def _field_name(obj: Any) -> str | None:
            return obj.get("name") if isinstance(obj, dict) else None

        # Comments
        total = comments_response.get("total", 0)
        raw_comments = comments_response.get("comments", [])
        if total > len(raw_comments):
            logger.warning(
                "%s has %d comments but only %d fetched (max 100). "
                "Use the Jira UI or increase maxResults for the full history.",
                ticket_key, total, len(raw_comments),
            )

        comments = [
            Comment(
                id=c.get("id", ""),
                author=_display_name(c.get("author")) or "Unknown",
                body_text=_adf_to_text(c.get("body", "")),
                created=c.get("created", ""),
                updated=c.get("updated", ""),
            )
            for c in raw_comments
        ]

        # Acceptance criteria
        ac_raw = f.get(ac_field)
        acceptance_criteria = _adf_to_text(ac_raw) if ac_raw else None

        return TicketDetails(
            key=ticket_key,
            url=f"{base_url}/browse/{ticket_key}",
            summary=f.get("summary", ""),
            description_text=_adf_to_text(f.get("description")),
            status=_field_name(f.get("status")) or "Unknown",
            priority=_field_name(f.get("priority")),
            issue_type=_field_name(f.get("issuetype")) or "Unknown",
            assignee=_display_name(f.get("assignee")),
            reporter=_display_name(f.get("reporter")),
            labels=f.get("labels", []),
            comments=comments,
            acceptance_criteria=acceptance_criteria,
            created=f.get("created", ""),
            updated=f.get("updated", ""),
        )


def _build_arg_parser() -> argparse.ArgumentParser:
    """Build CLI parser for running Jira client manually."""
    parser = argparse.ArgumentParser(
        description="Run Jira client standalone for manual testing."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    get_ticket = subparsers.add_parser(
        "get-ticket", help="Fetch a Jira ticket and print normalized JSON output."
    )
    get_ticket.add_argument("ticket_key", help="Jira key, e.g. PROJ-123")

    add_comment = subparsers.add_parser(
        "add-comment", help="Post a plain-text comment to a Jira ticket."
    )
    add_comment.add_argument("ticket_key", help="Jira key, e.g. PROJ-123")
    add_comment.add_argument("text", help="Comment text")

    return parser


def _validate_env() -> None:
    """Ensure required Jira environment variables are present before running CLI."""
    required = ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN")
    missing = [key for key in required if not os.environ.get(key)]
    if missing:
        missing_list = ", ".join(missing)
        raise JiraError(
            "Missing required environment variable(s): "
            f"{missing_list}. Set them and try again."
        )


async def _run_cli(args: argparse.Namespace) -> int:
    """Execute selected CLI command and return process exit code."""
    _validate_env()

    try:
        async with JiraClient() as client:
            if args.command == "get-ticket":
                ticket = await client.get_ticket(args.ticket_key)
                print(json.dumps(asdict(ticket), indent=2))
                return 0

            if args.command == "add-comment":
                response = await client.add_comment(args.ticket_key, args.text)
                print(json.dumps(response, indent=2))
                return 0

            raise JiraError(f"Unsupported command: {args.command}")
    except JiraError as exc:
        print(f"Jira error: {exc}")
        return 2
    except Exception as exc:  # pragma: no cover - CLI safeguard
        print(f"Unexpected error: {type(exc).__name__}: {exc}")
        return 1


def main() -> int:
    """CLI entrypoint for manual Jira client testing."""
    load_dotenv()
    parser = _build_arg_parser()
    args = parser.parse_args()
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
