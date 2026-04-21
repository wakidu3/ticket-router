"""
LangGraph ticket classifier.

Graph:  extract_signals  →  classify  →  explain

Run from the project root:
    python -m src.classifier.agent "Login broken on mobile Safari"
    python -m src.classifier.agent "Login broken on mobile Safari" "Full description here"
"""

from __future__ import annotations

import json
import os
import logging
import re
import sys
from typing import TypedDict, Any, Optional, Union

from langchain_aws import ChatBedrockConverse
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, StateGraph

from .prompts import (
    CLASSIFICATION_TO_TEAM,
    CLASSIFY_SYSTEM_PROMPT,
    EXPLAIN_SYSTEM_PROMPT,
    VALID_CLASSIFICATIONS,
    VALIDATION_FALLBACK,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Model factory — one place to swap / inject a mock in tests
# ---------------------------------------------------------------------------

_DEFAULT_MODEL = "claude-sonnet-4-6"


def _make_model(model: str = _DEFAULT_MODEL) -> ChatBedrockConverse:
    extra: dict[str,any] = {}
    extra["additional_model_request_fields"] = {
            "thinking": {"type": "enabled", "budget_tokens": 4096}
        }
    return ChatBedrockConverse(
        model_id=os.environ.get("BEDROCK_MODEL_ID", model),
        provider="anthropic",
        endpoint_url=os.environ.get("BEDROCK_ENDPOINT_URL"),
        region_name=os.environ.get("BEDROCK_REGION"),
        max_tokens=64000,
        temperature=1,
        # top_p=top_p, # Bedrock Anthropic models don't support both temparature and top_p and it causes errors if included in the request.
        verbose=False,
        **extra,
    )

# Tests replace this at the module level before building the graph.
_model_factory = _make_model


def _extract_text(response: Any) -> str:
    """Extract plain text from a model response.

    When extended thinking is enabled the content is a list of blocks
    e.g. [{"type": "thinking", ...}, {"type": "text", "text": "..."}].
    When disabled it is a plain string.
    """
    content = getattr(response, "content", None) or str(response)
    if isinstance(content, list):
        parts = [
            block.get("text", "") if isinstance(block, dict) else str(block)
            for block in content
            if not isinstance(block, dict) or block.get("type") == "text"
        ]
        return "".join(parts)
    return str(content)


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


class ClassifierState(TypedDict, total=False):
    # ── Inputs ──────────────────────────────────────────────────────────────
    ticket_title: str           # ticket summary / title
    ticket_text: str            # full description body (may be empty)

    # ── Node 1 output ───────────────────────────────────────────────────────
    signals: list[str]          # key phrases extracted from title + body

    # ── Node 2 output ───────────────────────────────────────────────────────
    classification: str         # bug | feature | question | duplicate
    confidence: float           # 0.0 – 1.0

    # ── Node 3 output ───────────────────────────────────────────────────────
    reasoning: str              # 1–2 sentence human-readable explanation
    team: str                   # owning team derived from classification


# ---------------------------------------------------------------------------
# Signal patterns (pure Python — no LLM, fully deterministic)
# ---------------------------------------------------------------------------

_BUG_PATTERNS = re.compile(
    r"\b(error|exception|crash|fail(ed|ure)?|broken|not work(ing)?|"
    r"bug|issue|problem|regression|wrong|incorrect|unexpected|500|404)\b",
    re.I,
)
_FEATURE_PATTERNS = re.compile(
    r"\b(add|support|feature|request|enhance(ment)?|improve(ment)?|"
    r"allow|enable|implement|new|should be able|would like|wish|want)\b",
    re.I,
)
_QUESTION_PATTERNS = re.compile(
    r"\b(how|what|why|where|when|who|is it possible|can (i|we)|help|confused|"
    r"understand|documentation|does it)\b",
    re.I,
)
_DUPLICATE_PATTERNS = re.compile(
    r"\b(duplicate|same as|already (reported|exists|filed)|see also|ref(erencing)?)\b",
    re.I,
)

_SIGNAL_MAP = {
    "bug": _BUG_PATTERNS,
    "feature": _FEATURE_PATTERNS,
    "question": _QUESTION_PATTERNS,
    "duplicate": _DUPLICATE_PATTERNS,
}


def _extract_signal_phrases(text: str, max_len: int = 60) -> list[str]:
    """Return a deduplicated list of matched signal phrases (category: phrase)."""
    seen: set[str] = set()
    signals: list[str] = []
    for category, pattern in _SIGNAL_MAP.items():
        for match in pattern.finditer(text):
            # grab a small window around the match for context
            start = max(0, match.start() - 20)
            end = min(len(text), match.end() + 20)
            phrase = text[start:end].strip().replace("\n", " ")
            phrase = phrase[:max_len]
            key = f"{category}:{phrase.lower()}"
            if key not in seen:
                seen.add(key)
                signals.append(f"[{category}] {phrase}")
    return signals


# ---------------------------------------------------------------------------
# Node 1 — extract_signals
# ---------------------------------------------------------------------------


def extract_signals(state: ClassifierState) -> ClassifierState:
    """Pure-Python node: pull key phrases from title + body."""
    title = state.get("ticket_title", "")
    body = state.get("ticket_text", "") or ""
    combined = f"{title}\n{body}"[:4000]   # guard against huge payloads

    signals = _extract_signal_phrases(combined)
    logger.debug("Extracted %d signals from ticket", len(signals))
    return {"signals": signals}


# ---------------------------------------------------------------------------
# Node 2 — classify
# ---------------------------------------------------------------------------


def classify(state: ClassifierState) -> ClassifierState:
    """LLM node: classify the ticket, return classification + confidence."""
    title = state.get("ticket_title", "")
    body = state.get("ticket_text", "") or ""
    signals = state.get("signals", [])

    user_content = (
        f"Title: {title}\n\n"
        f"Body:\n{body[:2000]}\n\n"
        f"Extracted signals:\n" + ("\n".join(signals) if signals else "(none)")
    )

    model = _model_factory()
    response = model.invoke(
        [
            SystemMessage(content=CLASSIFY_SYSTEM_PROMPT),
            HumanMessage(content=user_content),
        ]
    )

    raw = _extract_text(response)

    try:
        data = json.loads(raw)
        cls = data.get("classification", VALIDATION_FALLBACK).strip().lower()
        if cls not in VALID_CLASSIFICATIONS:
            logger.warning("LLM returned unknown classification %r; using fallback", cls)
            cls = VALIDATION_FALLBACK
        confidence = float(data.get("confidence", 0.0))
    except (json.JSONDecodeError, TypeError, ValueError):
        logger.warning("LLM returned non-JSON in classify node; using fallback")
        cls = VALIDATION_FALLBACK
        confidence = 0.0

    return {"classification": cls, "confidence": confidence}


# ---------------------------------------------------------------------------
# Node 3 — explain
# ---------------------------------------------------------------------------


def explain(state: ClassifierState) -> ClassifierState:
    """LLM node: generate 1–2 sentence reasoning; derive team from classification."""
    title = state.get("ticket_title", "")
    body = state.get("ticket_text", "") or ""
    signals = state.get("signals", [])
    classification = state.get("classification", VALIDATION_FALLBACK)

    user_content = (
        f"Ticket title: {title}\n\n"
        f"Body:\n{body[:1000]}\n\n"
        f"Signals:\n" + ("\n".join(signals) if signals else "(none)") + "\n\n"
        f"Classification assigned: {classification}"
    )

    model = _model_factory()
    response = model.invoke(
        [
            SystemMessage(content=EXPLAIN_SYSTEM_PROMPT),
            HumanMessage(content=user_content),
        ]
    )

    reasoning = _extract_text(response).strip()

    team = CLASSIFICATION_TO_TEAM.get(classification, "Support")
    return {"reasoning": reasoning, "team": team}


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------


def build_classifier_graph():
    graph = StateGraph(ClassifierState)

    graph.add_node("extract_signals", extract_signals)
    graph.add_node("classify", classify)
    graph.add_node("explain", explain)

    graph.set_entry_point("extract_signals")
    graph.add_edge("extract_signals", "classify")
    graph.add_edge("classify", "explain")
    graph.add_edge("explain", END)

    return graph.compile()


classifier_graph = build_classifier_graph()


# ---------------------------------------------------------------------------
# CLI  ──  python -m src.classifier.agent "<title>" ["<body>"]
# ---------------------------------------------------------------------------


def _print_result(result: ClassifierState) -> None:
    sep = "-" * 50
    print(sep)
    print(f"  Classification : {result.get('classification', '?').upper()}")
    print(f"  Confidence     : {result.get('confidence', 0.0):.0%}")
    print(f"  Team           : {result.get('team', '?')}")
    print(f"  Signals found  : {len(result.get('signals', []))}")
    print()
    print("  Reasoning:")
    for line in (result.get("reasoning") or "").splitlines():
        print(f"    {line}")
    print(sep)


async def _run_cli(title: str, body: str) -> None:
    import asyncio  # noqa: F401 — already imported by caller
    result = await classifier_graph.ainvoke(
        {"ticket_title": title, "ticket_text": body}
    )
    _print_result(result)


if __name__ == "__main__":
    import asyncio

    if len(sys.argv) < 2:
        print("Usage: python -m src.classifier.agent \"<title>\" [\"<body>\"]")
        sys.exit(1)

    _title = sys.argv[1]
    _body = sys.argv[2] if len(sys.argv) > 2 else ""
    asyncio.run(_run_cli(_title, _body))
