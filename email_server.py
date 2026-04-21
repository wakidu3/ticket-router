"""Simple SMTP email sender with Gmail SSL/STARTTLS fallback."""

import smtplib
import os
from email.message import EmailMessage

SMTP_HOST = "smtp.gmail.com"
SMTP_TIMEOUT_SECONDS = 15
SMTP_USER = os.environ.get("SMTP_USER", "wakidu3@gmail.com")
SMTP_PASS = os.environ.get("SMTP_PASS", "zget armm xvlv pxim")
# Example: yourname@gmail.com
RECIPIENT = "wakidu3@gmail.com"



def build_message() -> EmailMessage:
    """Build the email payload to be sent."""
    msg = EmailMessage()
    msg["Subject"] = "Hello from Python (No Attachments)"
    msg["From"] = "ticket.router@noreply.com"
    msg["To"] = RECIPIENT
    msg.set_content("Hi!\n\nThis email was sent from Python using Gmail SMTP.\n(No attachments)\n")
    return msg


def send_via_ssl(msg: EmailMessage) -> None:
    """Send email through Gmail SSL endpoint (port 465)."""
    with smtplib.SMTP_SSL(SMTP_HOST, 465, timeout=SMTP_TIMEOUT_SECONDS) as smtp:
        smtp.login(SMTP_USER, SMTP_PASS)
        smtp.send_message(msg)


def send_via_starttls(msg: EmailMessage) -> None:
    """Send email through Gmail STARTTLS endpoint (port 587)."""
    with smtplib.SMTP(SMTP_HOST, 587, timeout=SMTP_TIMEOUT_SECONDS) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.ehlo()
        smtp.login(SMTP_USER, SMTP_PASS)
        smtp.send_message(msg)


def is_socket_access_error(err: Exception) -> bool:
    """Return True when the error is Windows socket permission denial."""
    return isinstance(err, OSError) and getattr(err, "winerror", None) == 10013


def main() -> None:
    """Try both SMTP modes and print a clear result."""
    if not SMTP_USER or not SMTP_PASS:
        print("Missing environment variables: SMTP_USER and/or SMTP_PASS.")
        print("Set them before running this script.")
        return

    msg = build_message()
    errors = []

    for method_name, sender in (
        ("SMTP_SSL (465)", send_via_ssl),
        ("SMTP STARTTLS (587)", send_via_starttls),
    ):
        try:
            sender(msg)
            print(f"Email sent successfully using {method_name}.")
            return
        except Exception as exc:
            errors.append((method_name, exc))
            print(f"{method_name} failed: {exc}")

    if any(is_socket_access_error(exc) for _, exc in errors):
        print(
            "\nNetwork blocked (WinError 10013): outbound SMTP is being denied by local/corporate security policy."
        )
        print("Try another network or allow outbound TCP to smtp.gmail.com ports 465/587.")
    else:
        print("\nCould not send email. Last error details:")
        for method_name, exc in errors:
            print(f"- {method_name}: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
