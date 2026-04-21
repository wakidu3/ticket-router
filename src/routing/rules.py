"""
Routing rules: map a classification to a Team.
"""

from __future__ import annotations

import logging

from .teams import FALLBACK_TEAM, Team, get_team

logger = logging.getLogger(__name__)


def route_ticket(classification: str) -> Team:
    """Return the Team responsible for this classification."""
    team = get_team(classification)
    if team is FALLBACK_TEAM and classification not in {"question"}:
        logger.warning(
            "Unrecognised classification %r; falling back to %s", classification, team.name
        )
    else:
        logger.info("Routing classification=%r to team=%s (%s)", classification, team.name, team.email)
    return team
