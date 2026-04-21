"""
One-shot CLI: fetch a Jira ticket and run the full pipeline.

Usage:
    python -m src.cli PROJ-123
"""

from __future__ import annotations

import asyncio
import logging
import sys

from dotenv import load_dotenv
from src.classifier.agent import classifier_graph
from src.integrations.email_client import EmailClient
from src.integrations.jira_client import JiraClient, JiraError
from src.routing.rules import route_ticket

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
)
logger = logging.getLogger(__name__)


async def run(ticket_key: str) -> int:
    """Fetch → classify → route → email. Returns process exit code."""
    print(f"[1/4] Fetching {ticket_key} from Jira ...")
    async with JiraClient() as jira:
        try:
            ticket = await jira.get_ticket(ticket_key)
        except JiraError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

    print(f"      summary  : {ticket.summary}")
    print(f"      type     : {ticket.issue_type}  |  priority: {ticket.priority}")

    print("[2/4] Classifying ...")
    result = await classifier_graph.ainvoke(
        {"ticket_title": ticket.summary, "ticket_text": ticket.description_text}
    )
    classification: str = result["classification"]
    confidence: float = result["confidence"]
    reasoning: str = result.get("reasoning", "")

    print(f"      class    : {classification.upper()}  ({confidence:.0%} confidence)")
    print(f"      reasoning: {reasoning}")

    print("[3/4] Routing ...")
    team = route_ticket(classification)
    print(f"      team     : {team.name} <{team.email}>")

    print("[4/4] Sending email notification ...")
    try:
        EmailClient().send_routing_notification(
            to=team.email,
            subject_prefix=team.subject_prefix,
            ticket_key=ticket.key,
            ticket_title=ticket.summary,
            classification=classification,
            confidence=confidence,
            reasoning=reasoning,
            description=ticket.description_text,
            jira_url=ticket.url,
            team_name=team.name,
        )
        print("      done.")
    except Exception as exc:
        print(f"WARNING: email failed — {exc}", file=sys.stderr)

    print(f"\nDone. {ticket.key} classified as {classification.upper()} and routed to {team.name}.")
    return 0


def main() -> int:
    load_dotenv()
    if len(sys.argv) != 2:
        print("Usage: python -m src.cli <TICKET-KEY>  e.g.  python -m src.cli TR-1", file=sys.stderr)
        return 1
    return asyncio.run(run(sys.argv[1]))


if __name__ == "__main__":
    raise SystemExit(main())
