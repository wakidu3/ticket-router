"""
Tests for the LangGraph classifier.

All tests that touch an LLM node patch `src.classifier.agent._model_factory`
so no real API calls are made and results are fully deterministic.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import src.classifier.agent as agent_module
from src.classifier.agent import (
    ClassifierState,
    classify,
    explain,
    extract_signals,
)
from src.classifier.prompts import (
    CLASSIFICATION_TO_TEAM,
    VALID_CLASSIFICATIONS,
    VALIDATION_FALLBACK,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mock_llm(json_or_text: str) -> MagicMock:
    """Return a model factory mock whose .invoke() returns the given string."""
    response = MagicMock()
    response.content = json_or_text
    model = MagicMock()
    model.invoke.return_value = response
    factory = MagicMock(return_value=model)
    return factory


# ---------------------------------------------------------------------------
# Node 1 — extract_signals (pure Python, no mock needed)
# ---------------------------------------------------------------------------


def test_extract_signals_detects_bug_words():
    state: ClassifierState = {
        "ticket_title": "Login button broken",
        "ticket_text": "Clicking login fails with a 500 error.",
    }
    result = extract_signals(state)
    assert any("bug" in s for s in result["signals"])


def test_extract_signals_detects_feature_words():
    state: ClassifierState = {
        "ticket_title": "Add dark mode support",
        "ticket_text": "We would like to enable a dark theme.",
    }
    result = extract_signals(state)
    assert any("feature" in s for s in result["signals"])


def test_extract_signals_detects_question_words():
    state: ClassifierState = {
        "ticket_title": "How do I reset my password?",
        "ticket_text": "I cannot find the reset link. Can I get help?",
    }
    result = extract_signals(state)
    assert any("question" in s for s in result["signals"])


def test_extract_signals_detects_duplicate_words():
    state: ClassifierState = {
        "ticket_title": "Duplicate of PROJ-10",
        "ticket_text": "Same as the issue already reported last week.",
    }
    result = extract_signals(state)
    assert any("duplicate" in s for s in result["signals"])


def test_extract_signals_returns_list_for_empty_input():
    result = extract_signals({})
    assert isinstance(result["signals"], list)


def test_extract_signals_truncates_long_body():
    long_body = "error " * 2000
    result = extract_signals({"ticket_title": "t", "ticket_text": long_body})
    # Signals still extracted; key thing is the node doesn't raise.
    assert isinstance(result["signals"], list)


def test_extract_signals_deduplicates():
    state: ClassifierState = {
        "ticket_title": "error error error",
        "ticket_text": "error error error",
    }
    result = extract_signals(state)
    # All signals should be unique strings.
    assert len(result["signals"]) == len(set(result["signals"]))


# ---------------------------------------------------------------------------
# Node 2 — classify (LLM mocked)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cls", list(VALID_CLASSIFICATIONS))
def test_classify_returns_each_valid_class(cls: str):
    factory = _mock_llm(f'{{"classification":"{cls}","confidence":0.9}}')
    with patch.object(agent_module, "_model_factory", factory):
        result = classify({"ticket_title": "t", "ticket_text": "b", "signals": []})
    assert result["classification"] == cls
    assert result["confidence"] == pytest.approx(0.9)


def test_classify_normalises_uppercase():
    factory = _mock_llm('{"classification":"BUG","confidence":0.8}')
    with patch.object(agent_module, "_model_factory", factory):
        result = classify({"ticket_title": "t", "ticket_text": "", "signals": []})
    assert result["classification"] == "bug"


def test_classify_falls_back_on_bad_json():
    factory = _mock_llm("oops, not json")
    with patch.object(agent_module, "_model_factory", factory):
        result = classify({"ticket_title": "t", "ticket_text": "", "signals": []})
    assert result["classification"] == VALIDATION_FALLBACK
    assert result["confidence"] == pytest.approx(0.0)


def test_classify_falls_back_on_unknown_class():
    factory = _mock_llm('{"classification":"mystery","confidence":0.5}')
    with patch.object(agent_module, "_model_factory", factory):
        result = classify({"ticket_title": "t", "ticket_text": "", "signals": []})
    assert result["classification"] == VALIDATION_FALLBACK


def test_classify_includes_signals_in_prompt():
    """Signals must be forwarded to the LLM so they inform classification."""
    factory = _mock_llm('{"classification":"bug","confidence":0.95}')
    mock_model = factory.return_value

    with patch.object(agent_module, "_model_factory", factory):
        classify({
            "ticket_title": "crash",
            "ticket_text": "app crashes",
            "signals": ["[bug] crashes on startup"],
        })

    call_args = mock_model.invoke.call_args
    messages = call_args[0][0]        # positional first arg
    human_msg = messages[-1].content
    assert "crashes on startup" in human_msg


# ---------------------------------------------------------------------------
# Node 3 — explain (LLM mocked)
# ---------------------------------------------------------------------------


def test_explain_returns_reasoning_string():
    factory = _mock_llm("The title mentions 'broken', indicating a defect.")
    with patch.object(agent_module, "_model_factory", factory):
        result = explain({
            "ticket_title": "Login broken",
            "ticket_text": "",
            "signals": ["[bug] broken"],
            "classification": "bug",
        })
    assert "broken" in result["reasoning"]


@pytest.mark.parametrize("cls,expected_team", CLASSIFICATION_TO_TEAM.items())
def test_explain_derives_correct_team(cls: str, expected_team: str):
    factory = _mock_llm("Reasonable explanation.")
    with patch.object(agent_module, "_model_factory", factory):
        result = explain({
            "ticket_title": "t",
            "ticket_text": "",
            "signals": [],
            "classification": cls,
        })
    assert result["team"] == expected_team


def test_explain_falls_back_team_for_unknown_class():
    factory = _mock_llm("Some explanation.")
    with patch.object(agent_module, "_model_factory", factory):
        result = explain({
            "ticket_title": "t",
            "ticket_text": "",
            "signals": [],
            "classification": "bogus",
        })
    assert result["team"] == "Support"


def test_explain_strips_whitespace_from_reasoning():
    factory = _mock_llm("  \n  Trimmed reasoning.  \n  ")
    with patch.object(agent_module, "_model_factory", factory):
        result = explain({
            "ticket_title": "t",
            "ticket_text": "",
            "signals": [],
            "classification": "question",
        })
    assert result["reasoning"] == "Trimmed reasoning."


# ---------------------------------------------------------------------------
# Full graph (async, both LLM nodes mocked)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_full_graph_bug_ticket():
    classify_response = '{"classification":"bug","confidence":0.97}'
    explain_response = "The phrase 'not working' signals a defect. Safari is mentioned as the affected platform."

    call_count = 0

    def factory():
        nonlocal call_count
        response = MagicMock()
        response.content = classify_response if call_count == 0 else explain_response
        model = MagicMock()
        model.invoke.return_value = response
        call_count += 1
        return model

    with patch.object(agent_module, "_model_factory", factory):
        result = await agent_module.classifier_graph.ainvoke({
            "ticket_title": "Login not working on mobile Safari",
            "ticket_text": "Tapping the login button does nothing. Tested on iOS 17.",
        })

    assert result["classification"] == "bug"
    assert result["confidence"] == pytest.approx(0.97)
    assert result["team"] == "Backend"
    assert isinstance(result["reasoning"], str) and len(result["reasoning"]) > 0
    assert isinstance(result["signals"], list)


@pytest.mark.asyncio
async def test_full_graph_feature_ticket():
    call_count = 0

    def factory():
        nonlocal call_count
        response = MagicMock()
        response.content = (
            '{"classification":"feature","confidence":0.88}'
            if call_count == 0
            else "The request is for new dark-mode functionality."
        )
        model = MagicMock()
        model.invoke.return_value = response
        call_count += 1
        return model

    with patch.object(agent_module, "_model_factory", factory):
        result = await agent_module.classifier_graph.ainvoke({
            "ticket_title": "Add dark mode",
            "ticket_text": "We would like to support a dark theme across the app.",
        })

    assert result["classification"] == "feature"
    assert result["team"] == "Backend"


@pytest.mark.asyncio
async def test_full_graph_question_ticket():
    call_count = 0

    def factory():
        nonlocal call_count
        response = MagicMock()
        response.content = (
            '{"classification":"question","confidence":0.91}'
            if call_count == 0
            else "The user is asking for guidance, not reporting a bug."
        )
        model = MagicMock()
        model.invoke.return_value = response
        call_count += 1
        return model

    with patch.object(agent_module, "_model_factory", factory):
        result = await agent_module.classifier_graph.ainvoke({
            "ticket_title": "How do I export a CSV?",
            "ticket_text": "",
        })

    assert result["classification"] == "question"
    assert result["team"] == "Support"


@pytest.mark.asyncio
async def test_full_graph_llm_failure_returns_fallback():
    """If both LLM nodes return garbage, the graph should not raise."""
    factory = _mock_llm("💥 totally broken response")
    with patch.object(agent_module, "_model_factory", factory):
        result = await agent_module.classifier_graph.ainvoke({
            "ticket_title": "Something",
            "ticket_text": "",
        })
    assert result["classification"] == VALIDATION_FALLBACK
    assert "team" in result
