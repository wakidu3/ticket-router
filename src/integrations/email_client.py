"""
SMTP email sender — HTML routing notifications.

Required env vars: SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM
"""

from __future__ import annotations

import argparse
import html as html_lib
import logging
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

logger = logging.getLogger(__name__)

# Colour per classification — works in most email clients as inline style.
_BADGE_COLOURS: dict[str, str] = {
    "bug": "#d32f2f",
    "feature": "#1565c0",
    "question": "#e65100",
    "duplicate": "#6a1b9a",
}
_BADGE_DEFAULT = "#455a64"


# ---------------------------------------------------------------------------
# HTML template helpers
# ---------------------------------------------------------------------------


def _badge(classification: str) -> str:
    colour = _BADGE_COLOURS.get(classification, _BADGE_DEFAULT)
    label = html_lib.escape(classification.upper())
    return (
        f'<span style="background:{colour};color:#fff;padding:3px 10px;'
        f'border-radius:4px;font-size:12px;font-weight:bold;">{label}</span>'
    )


def _confidence_bar(confidence: float) -> str:
    pct = round(confidence * 100)
    colour = "#388e3c" if pct >= 80 else "#f57c00" if pct >= 50 else "#d32f2f"
    return (
        f'<div style="background:#e0e0e0;border-radius:4px;height:10px;width:200px;">'
        f'<div style="background:{colour};width:{pct}%;height:10px;border-radius:4px;"></div>'
        f'</div>'
        f'<span style="font-size:12px;color:#555;">&nbsp;{pct}%</span>'
    )


def _row(label: str, value: str) -> str:
    return (
        f'<tr>'
        f'<td style="padding:6px 12px;font-weight:bold;color:#555;'
        f'white-space:nowrap;vertical-align:top;">{html_lib.escape(label)}</td>'
        f'<td style="padding:6px 12px;">{value}</td>'
        f'</tr>'
    )


def build_html(
    ticket_key: str,
    ticket_title: str,
    classification: str,
    confidence: float,
    reasoning: str,
    description: str,
    jira_url: str,
    team_name: str,
) -> str:
    desc_html = (
        f'<pre style="background:#f5f5f5;padding:12px;border-radius:4px;'
        f'white-space:pre-wrap;word-break:break-word;font-size:13px;">'
        f'{html_lib.escape(description or "(no description)")}</pre>'
    )

    return f"""\
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"></head>
<body style="font-family:Arial,sans-serif;color:#212121;max-width:680px;margin:0 auto;padding:24px;">

  <div style="background:#1976d2;color:#fff;padding:16px 20px;border-radius:6px 6px 0 0;">
    <h2 style="margin:0;font-size:18px;">Ticket Routed to {html_lib.escape(team_name)}</h2>
  </div>

  <div style="border:1px solid #e0e0e0;border-top:none;border-radius:0 0 6px 6px;padding:20px;">

    <table style="border-collapse:collapse;width:100%;margin-bottom:20px;">
      {_row("Ticket", f'<a href="{html_lib.escape(jira_url)}" style="color:#1976d2;">{html_lib.escape(ticket_key)}</a>')}
      {_row("Title", html_lib.escape(ticket_title))}
      {_row("Classification", _badge(classification))}
      {_row("Confidence", _confidence_bar(confidence))}
    </table>

    <h3 style="font-size:14px;color:#555;margin:16px 0 6px;">Reasoning</h3>
    <p style="margin:0 0 20px;line-height:1.6;">{html_lib.escape(reasoning or "—")}</p>

    <h3 style="font-size:14px;color:#555;margin:16px 0 6px;">Description</h3>
    {desc_html}

    <hr style="border:none;border-top:1px solid #e0e0e0;margin:20px 0;">
    <a href="{html_lib.escape('/'.join(jira_url.split('/')[:3]))}" style="color:#1976d2;text-decoration:none;font-size:13px;">
      View {html_lib.escape(ticket_key)} in Jira &rarr;
    </a>

  </div>

  <p style="font-size:11px;color:#9e9e9e;margin-top:12px;">
    Sent by ticket-router &mdash; automated classification &amp; routing.
  </p>
</body>
</html>
"""


def build_plain(
    ticket_key: str,
    ticket_title: str,
    classification: str,
    confidence: float,
    reasoning: str,
    description: str,
    jira_url: str,
    team_name: str,
) -> str:
    pct = round(confidence * 100)
    return (
        f"Ticket routed to {team_name}\n"
        f"{'=' * 50}\n\n"
        f"Ticket      : {ticket_key}\n"
        f"Title       : {ticket_title}\n"
        f"Class.      : {classification.upper()}\n"
        f"Confidence  : {pct}%\n\n"
        f"Reasoning:\n{reasoning or '—'}\n\n"
        f"Description:\n{description or '(no description)'}\n\n"
        f"View in Jira: {jira_url}\n"
    )


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


SMTP_TIMEOUT_SECONDS = 15


def _is_socket_access_error(err: Exception) -> bool:
    """Return True when the error is Windows socket permission denial."""
    return isinstance(err, OSError) and getattr(err, "winerror", None) == 10013


class EmailClient:
    def __init__(self) -> None:
        self.host = os.environ["SMTP_HOST"]
        self.port = int(os.environ.get("SMTP_PORT", "465"))
        self.user = os.environ["SMTP_USER"]
        self.password = os.environ.get("SMTP_PASSWORD") or os.environ["SMTP_PASS"]
        self.from_addr = os.environ.get("SMTP_FROM", self.user)

    def _send_via_ssl(self, msg: MIMEMultipart) -> None:
        with smtplib.SMTP_SSL(self.host, self.port, timeout=SMTP_TIMEOUT_SECONDS) as smtp:
            smtp.login(self.user, self.password)
            smtp.send_message(msg)

    def _send_via_starttls(self, msg: MIMEMultipart) -> None:
        with smtplib.SMTP(self.host, 587, timeout=SMTP_TIMEOUT_SECONDS) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(self.user, self.password)
            smtp.send_message(msg)

    def send(self, to: str, subject: str, plain: str, html: str) -> None:
        """Send a multipart/alternative email. Tries SSL then STARTTLS."""
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = self.from_addr
        msg["To"] = to
        msg.attach(MIMEText(plain, "plain", "utf-8"))
        msg.attach(MIMEText(html, "html", "utf-8"))

        errors = []
        for method_name, sender in (
            ("SMTP_SSL (465)", self._send_via_ssl),
            ("SMTP STARTTLS (587)", self._send_via_starttls),
        ):
            try:
                sender(msg)
                logger.info("Email sent to=%s subject=%r via %s", to, subject, method_name)
                return
            except Exception as exc:
                errors.append((method_name, exc))
                logger.warning("%s failed: %s", method_name, exc)

        if any(_is_socket_access_error(exc) for _, exc in errors):
            raise OSError(
                "Network blocked (WinError 10013): outbound SMTP denied by local/corporate security policy."
            )
        last_method, last_exc = errors[-1]
        raise last_exc

    def send_routing_notification(
        self,
        *,
        to: str,
        subject_prefix: str = "",
        ticket_key: str,
        ticket_title: str,
        classification: str,
        confidence: float,
        reasoning: str,
        description: str,
        jira_url: str,
        team_name: str,
    ) -> None:
        prefix = f"{subject_prefix} " if subject_prefix else ""
        subject = f"{prefix}[{classification.upper()}] {ticket_key}: {ticket_title}"

        plain = build_plain(
            ticket_key=ticket_key,
            ticket_title=ticket_title,
            classification=classification,
            confidence=confidence,
            reasoning=reasoning,
            description=description,
            jira_url=jira_url,
            team_name=team_name,
        )
        html = build_html(
            ticket_key=ticket_key,
            ticket_title=ticket_title,
            classification=classification,
            confidence=confidence,
            reasoning=reasoning,
            description=description,
            jira_url=jira_url,
            team_name=team_name,
        )
        self.send(to=to, subject=subject, plain=plain, html=html)


def _build_arg_parser() -> argparse.ArgumentParser:
    """Build CLI parser for standalone EmailClient testing."""
    parser = argparse.ArgumentParser(
        description="Run EmailClient standalone for manual testing."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    send_parser = subparsers.add_parser(
        "send", help="Send a raw plain/html email message."
    )
    send_parser.add_argument("--to", required=True, help="Recipient email address")
    send_parser.add_argument("--subject", required=True, help="Email subject")
    send_parser.add_argument("--plain", required=True, help="Plain-text body")
    send_parser.add_argument("--html", required=True, help="HTML body")

    routing_parser = subparsers.add_parser(
        "send-routing", help="Send a routing notification using ticket fields."
    )
    routing_parser.add_argument("--to", required=True, help="Recipient email address")
    routing_parser.add_argument("--ticket-key", required=True, help="Ticket key, e.g. PROJ-123")
    routing_parser.add_argument("--ticket-title", required=True, help="Ticket title")
    routing_parser.add_argument("--classification", required=True, help="bug|feature|question|duplicate")
    routing_parser.add_argument("--confidence", type=float, required=True, help="Confidence between 0 and 1")
    routing_parser.add_argument("--reasoning", required=True, help="Classifier reasoning text")
    routing_parser.add_argument("--description", default="", help="Ticket description")
    routing_parser.add_argument("--jira-url", required=True, help="Jira browse URL")
    routing_parser.add_argument("--team-name", required=True, help="Destination team name")
    routing_parser.add_argument("--subject-prefix", default="", help="Optional subject prefix")

    return parser


def _validate_env() -> None:
    """Ensure required SMTP variables are set before executing CLI."""
    required = ("SMTP_HOST", "SMTP_USER")
    missing = [key for key in required if not os.environ.get(key)]
    if not os.environ.get("SMTP_PASSWORD") and not os.environ.get("SMTP_PASS"):
        missing.append("SMTP_PASSWORD or SMTP_PASS")
    if missing:
        missing_keys = ", ".join(missing)
        raise KeyError(f"Missing required SMTP env var(s): {missing_keys}")


def main() -> int:
    """CLI entrypoint for manual EmailClient testing."""
    parser = _build_arg_parser()
    args = parser.parse_args()

    try:
        _validate_env()
        client = EmailClient()

        if args.command == "send":
            client.send(to=args.to, subject=args.subject, plain=args.plain, html=args.html)
            print(f"Email sent to {args.to}")
            return 0

        if args.command == "send-routing":
            client.send_routing_notification(
                to=args.to,
                subject_prefix=args.subject_prefix,
                ticket_key=args.ticket_key,
                ticket_title=args.ticket_title,
                classification=args.classification,
                confidence=args.confidence,
                reasoning=args.reasoning,
                description=args.description,
                jira_url=args.jira_url,
                team_name=args.team_name,
            )
            print(f"Routing notification sent to {args.to}")
            return 0

        parser.error(f"Unsupported command: {args.command}")
        return 2
    except Exception as exc:
        print(f"Email client run failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
