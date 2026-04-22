"""
Tests for EmailClient.

All tests mock smtplib.SMTP_SSL so no real SMTP connection is made.
"""

from __future__ import annotations

import os
from email.mime.multipart import MIMEMultipart
from unittest.mock import MagicMock, call, patch

import pytest

from src.integrations.email_client import EmailClient, build_html, build_plain


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


SMTP_ENV = {
    "SMTP_HOST": "smtp.example.com",
    "SMTP_PORT": "465",
    "SMTP_USER": "sender@example.com",
    "SMTP_PASS": "s3cret",
    "SMTP_FROM": "ticket-router@example.com",
}

NOTIFICATION_KWARGS = dict(
    to="engineering@example.com",
    subject_prefix="",
    ticket_key="PROJ-99",
    ticket_title="Login button broken on Safari",
    classification="bug",
    confidence=0.95,
    reasoning="The word 'broken' and browser context indicate a defect.",
    description="Clicking login on Safari iOS 17 does nothing.",
    jira_url="https://acme.atlassian.net/browse/PROJ-99",
    team_name="Engineering",
)


@pytest.fixture()
def client(monkeypatch):
    for k, v in SMTP_ENV.items():
        monkeypatch.setenv(k, v)
    return EmailClient()


@pytest.fixture()
def mock_smtp():
    """Patch smtplib.SMTP_SSL and return the mock server instance."""
    server = MagicMock()
    with patch("smtplib.SMTP_SSL", return_value=server) as smtp_cls:
        # Make it work as a context manager.
        smtp_cls.return_value.__enter__ = MagicMock(return_value=server)
        smtp_cls.return_value.__exit__ = MagicMock(return_value=False)
        yield smtp_cls, server


# ---------------------------------------------------------------------------
# EmailClient.__init__
# ---------------------------------------------------------------------------


def test_client_reads_env_vars(monkeypatch):
    for k, v in SMTP_ENV.items():
        monkeypatch.setenv(k, v)
    c = EmailClient()
    assert c.host == "smtp.example.com"
    assert c.port == 465
    assert c.user == "sender@example.com"
    assert c.from_addr == "ticket-router@example.com"


def test_client_missing_env_raises(monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    with pytest.raises(KeyError):
        EmailClient()


def test_smtp_from_defaults_to_user(monkeypatch):
    env = {**SMTP_ENV}
    env.pop("SMTP_FROM")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SMTP_FROM", raising=False)
    c = EmailClient()
    assert c.from_addr == c.user


# ---------------------------------------------------------------------------
# EmailClient.send — SMTP interactions
# ---------------------------------------------------------------------------


def test_send_connects_to_correct_host_and_port(client, mock_smtp):
    smtp_cls, server = mock_smtp
    client.send(
        to="eng@example.com",
        subject="Test subject",
        plain="plain body",
        html="<p>html body</p>",
    )
    smtp_cls.assert_called_once_with("smtp.example.com", 465, timeout=15)


def test_send_respects_custom_smtp_port(monkeypatch, mock_smtp):
    """SMTP_PORT env var must be used — not hardcoded 465."""
    smtp_cls, server = mock_smtp
    env = {**SMTP_ENV, "SMTP_PORT": "2525"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    c = EmailClient()
    c.send(to="eng@example.com", subject="s", plain="p", html="<p>h</p>")
    smtp_cls.assert_called_once_with("smtp.example.com", 2525, timeout=15)


def test_send_logs_in_with_correct_credentials(client, mock_smtp):
    _, server = mock_smtp
    client.send(to="x@example.com", subject="s", plain="p", html="<p>h</p>")
    server.login.assert_called_once_with("sender@example.com", "s3cret")


def test_send_calls_send_message_with_correct_from_and_to(client, mock_smtp):
    _, server = mock_smtp
    client.send(to="eng@example.com", subject="s", plain="p", html="<p>h</p>")
    msg = server.send_message.call_args[0][0]
    assert msg["From"] == "ticket-router@example.com"
    assert msg["To"] == "eng@example.com"


def test_send_message_has_both_parts(client, mock_smtp):
    _, server = mock_smtp
    client.send(to="x@example.com", subject="Hello", plain="plain text", html="<b>bold</b>")
    msg = server.send_message.call_args[0][0]
    content_types = [part.get_content_type() for part in msg.walk()]
    assert "text/plain" in content_types
    assert "text/html" in content_types


def test_send_sets_subject_header(client, mock_smtp):
    _, server = mock_smtp
    client.send(to="x@example.com", subject="My Subject", plain="p", html="<p>h</p>")
    msg = server.send_message.call_args[0][0]
    assert "My Subject" in msg["Subject"]


def test_send_propagates_smtp_exception(client, mock_smtp):
    _, server = mock_smtp
    server.login.side_effect = Exception("Auth failed")
    with patch.object(client, "_send_via_starttls", side_effect=Exception("Auth failed")):
        with pytest.raises(Exception, match="Auth failed"):
            client.send(to="x@example.com", subject="s", plain="p", html="<p/>")


# ---------------------------------------------------------------------------
# EmailClient.send_routing_notification — subject line
# ---------------------------------------------------------------------------


def test_notification_subject_contains_key_and_class(client, mock_smtp):
    _, server = mock_smtp
    client.send_routing_notification(**NOTIFICATION_KWARGS)
    msg = server.send_message.call_args[0][0]
    subject = msg["Subject"]
    assert "PROJ-99" in subject
    assert "BUG" in subject


def test_notification_duplicate_prefix_in_subject(client, mock_smtp, monkeypatch):
    _, server = mock_smtp
    kwargs = {**NOTIFICATION_KWARGS, "classification": "duplicate", "subject_prefix": "[DUPLICATE]", "to": "triage@example.com"}
    client.send_routing_notification(**kwargs)
    msg = server.send_message.call_args[0][0]
    assert msg["Subject"].startswith("[DUPLICATE]")


def test_notification_no_prefix_for_bug(client, mock_smtp):
    _, server = mock_smtp
    client.send_routing_notification(**NOTIFICATION_KWARGS)
    msg = server.send_message.call_args[0][0]
    assert not msg["Subject"].startswith("[DUPLICATE]")


# ---------------------------------------------------------------------------
# HTML body content
# ---------------------------------------------------------------------------


def test_html_contains_ticket_key():
    h = build_html(**{k: v for k, v in NOTIFICATION_KWARGS.items() if k != "to" and k != "subject_prefix"})
    assert "PROJ-99" in h


def test_html_contains_title():
    h = build_html(**{k: v for k, v in NOTIFICATION_KWARGS.items() if k != "to" and k != "subject_prefix"})
    assert "Login button broken on Safari" in h


def test_html_contains_classification_badge():
    h = build_html(**{k: v for k, v in NOTIFICATION_KWARGS.items() if k != "to" and k != "subject_prefix"})
    assert "BUG" in h


def test_html_contains_reasoning():
    h = build_html(**{k: v for k, v in NOTIFICATION_KWARGS.items() if k != "to" and k != "subject_prefix"})
    assert "broken" in h


def test_html_contains_description():
    h = build_html(**{k: v for k, v in NOTIFICATION_KWARGS.items() if k != "to" and k != "subject_prefix"})
    assert "Safari iOS 17" in h


def test_html_contains_jira_link():
    h = build_html(**{k: v for k, v in NOTIFICATION_KWARGS.items() if k != "to" and k != "subject_prefix"})
    assert "acme.atlassian.net/browse/PROJ-99" in h


def test_html_escapes_special_chars():
    h = build_html(
        ticket_key="XSS-1",
        ticket_title='<script>alert("xss")</script>',
        classification="bug",
        confidence=0.9,
        reasoning="test",
        description="desc",
        jira_url="https://example.com/browse/XSS-1",
        team_name="Engineering",
    )
    assert "<script>" not in h
    assert "&lt;script&gt;" in h


# ---------------------------------------------------------------------------
# Plain-text body
# ---------------------------------------------------------------------------


def test_plain_contains_all_key_fields():
    p = build_plain(**{k: v for k, v in NOTIFICATION_KWARGS.items() if k != "to" and k != "subject_prefix"})
    assert "PROJ-99" in p
    assert "BUG" in p
    assert "95%" in p
    assert "Safari iOS 17" in p
    assert "acme.atlassian.net" in p


def test_plain_empty_description_shows_placeholder():
    p = build_plain(
        ticket_key="T-1", ticket_title="t", classification="question",
        confidence=0.5, reasoning="r", description="",
        jira_url="https://x.com", team_name="Support",
    )
    assert "(no description)" in p
