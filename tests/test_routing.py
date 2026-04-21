"""
Tests for routing rules and team configuration.
"""

import pytest

from src.routing.rules import route_ticket
from src.routing.teams import CLASSIFICATION_TO_TEAM, FALLBACK_TEAM, get_team


# ---------------------------------------------------------------------------
# get_team / CLASSIFICATION_TO_TEAM
# ---------------------------------------------------------------------------


def test_bug_maps_to_engineering():
    team = get_team("bug")
    assert team.name == "Engineering"
    assert "@" in team.email
    assert team.subject_prefix == ""


def test_feature_maps_to_product():
    team = get_team("feature")
    assert team.name == "Product"
    assert "@" in team.email
    assert team.subject_prefix == ""


def test_question_maps_to_support():
    team = get_team("question")
    assert team.name == "Support"
    assert "@" in team.email
    assert team.subject_prefix == ""


def test_duplicate_maps_to_triage():
    team = get_team("duplicate")
    assert team.name == "Triage"
    assert "@" in team.email
    assert team.subject_prefix == "[DUPLICATE]"


def test_unknown_classification_returns_fallback():
    team = get_team("mystery")
    assert team == FALLBACK_TEAM


def test_all_classifications_have_valid_emails():
    for cls, team in CLASSIFICATION_TO_TEAM.items():
        assert "@" in team.email, f"Team for {cls!r} has no valid email"


# ---------------------------------------------------------------------------
# route_ticket
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cls", ["bug", "feature", "question", "duplicate"])
def test_route_ticket_correct_email(cls: str):
    team = route_ticket(cls)
    assert "@" in team.email


def test_route_ticket_unknown_returns_fallback():
    team = route_ticket("not_a_class")
    assert team == FALLBACK_TEAM


def test_duplicate_has_subject_prefix():
    team = route_ticket("duplicate")
    assert "[DUPLICATE]" in team.subject_prefix


def test_route_ticket_returns_team_with_name():
    for cls in ("bug", "feature", "question", "duplicate"):
        team = route_ticket(cls)
        assert team.name, f"Team for {cls!r} has no name"
