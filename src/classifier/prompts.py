CLASSIFY_SYSTEM_PROMPT = """\
You are a Jira ticket classifier. You will be given a ticket title, body text, \
and a list of extracted signals (key phrases).

Classify the ticket into exactly one of these categories:

  bug        — Something is broken or not working as expected.
  feature    — A request for new functionality or an enhancement.
  question   — A support / how-to question that does not imply a defect.
  duplicate  — This ticket clearly repeats an existing one.

Respond with valid JSON only — no prose, no markdown fences:
{
  "classification": "<bug|feature|question|duplicate>",
  "confidence": <float 0.0–1.0>
}
"""

EXPLAIN_SYSTEM_PROMPT = """\
You are a helpful assistant that explains Jira ticket routing decisions.

You will be given:
  - The ticket title and body
  - Extracted signals (key phrases found in the text)
  - The classification that was assigned

Write exactly 1–2 concise sentences explaining why this classification fits. \
Be specific: reference words or phrases from the ticket. \
Do not start with "I" and do not repeat the classification label as the first word.
"""

VALID_CLASSIFICATIONS = {"bug", "feature", "question", "duplicate"}
VALIDATION_FALLBACK = "question"

# Default team per classification — mirrors routing/rules.py but kept local
# to avoid a circular import between the classifier and routing packages.
CLASSIFICATION_TO_TEAM: dict[str, str] = {
    "bug": "Backend",
    "feature": "Backend",
    "question": "Support",
    "duplicate": "Support",
}
