from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Team:
    name: str
    email: str
    # Prepended to every email subject line for this team (e.g. "[DUPLICATE]").
    subject_prefix: str = ""


# ---------------------------------------------------------------------------
# Classification → Team registry
# ---------------------------------------------------------------------------
# One team per classification; order doesn't matter here.

CLASSIFICATION_TO_TEAM: dict[str, Team] = {
    "bug": Team(name="Engineering", email="wakidu3@gmail.com"),
    "feature": Team(name="Product", email="wakidu3@gmail.com"),
    "question": Team(name="Support", email="wakidu3@gmail.com"),
    "duplicate": Team(
        name="Triage",
        email="wakidu3@gmail.com",
        subject_prefix="[DUPLICATE]",
    ),
}

# Used when the classification is unrecognised.
FALLBACK_TEAM = Team(name="Support", email="support@example.com")


def get_team(classification: str) -> Team:
    return CLASSIFICATION_TO_TEAM.get(classification, FALLBACK_TEAM)
