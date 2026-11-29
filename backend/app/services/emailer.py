"""Transactional email (verification, password reset, trial reminders) over SMTP.

Disabled until SMTP_HOST / SMTP_USER / SMTP_PASSWORD / SMTP_FROM are set in the
environment. When disabled, callers get False and show an alternative (e.g. an
admin-generated reset link) instead of pretending an email was sent.
"""
from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage


def configured() -> bool:
    return all(os.getenv(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"))


def send(to: str, subject: str, body: str) -> bool:
    if not configured():
        return False
    msg = EmailMessage()
    msg["From"] = os.getenv("SMTP_FROM")
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    return _deliver(msg)


def _deliver(msg: EmailMessage) -> bool:
    port = int(os.getenv("SMTP_PORT", "587"))
    try:
        if port == 465:
            with smtplib.SMTP_SSL(os.getenv("SMTP_HOST"), port, context=ssl.create_default_context(), timeout=20) as s:
                s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD"))
                s.send_message(msg)
        else:
            with smtplib.SMTP(os.getenv("SMTP_HOST"), port, timeout=20) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD"))
                s.send_message(msg)
        return True
    except (smtplib.SMTPException, OSError):
        return False


def _html(subject: str, lines: list[str], code: str | None) -> str:
    from html import escape
    paras = "".join(f'<p style="margin:0 0 12px">{escape(line)}</p>' if line else "" for line in lines)
    code_html = (f'<p style="font:600 28px/1.2 ui-monospace,Consolas,monospace;letter-spacing:6px;margin:8px 0 18px;'
                 f'color:#0a0f1d">{escape(code)}</p>') if code else ""
    return (f'<div style="font:15px/1.55 -apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#161a22;max-width:520px;margin:0 auto;padding:24px">'
            f'<p style="font-weight:700;font-size:17px;margin:0 0 16px">JobPilot</p><h1 style="font-size:20px;margin:0 0 14px">{escape(subject)}</h1>'
            f'{code_html}{paras}<p style="color:#6b7385;font-size:12px;margin-top:24px">This is an automated security message from JobPilot. '
            f'JobPilot will never ask you for your password or one-time codes.</p></div>')


def send_template(to: str, subject: str, lines: list[str], code: str | None = None) -> bool:
    """Branded plain-text + HTML email. Codes are shown prominently but never logged."""
    if not configured():
        return False
    text = "\n".join(([f"Your code: {code}", ""] if code else []) + lines +
                     ["", "— JobPilot (automated security message; we never ask for your password or codes)"])
    msg = EmailMessage()
    msg["From"] = os.getenv("SMTP_FROM")
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    msg.add_alternative(_html(subject, lines, code), subtype="html")
    return _deliver(msg)


def send_code(to: str, purpose: str, code: str, minutes: int) -> bool:
    titles = {"verify_email": "Verify your JobPilot email", "reset_password": "Your JobPilot password reset code",
              "step_up": "Confirm a sensitive action on JobPilot", "email_change_new": "Confirm your new JobPilot email address"}
    what = {"verify_email": "verify your email address", "reset_password": "reset your password",
            "step_up": "confirm a sensitive account action", "email_change_new": "confirm this new email address"}[purpose]
    return send_template(to, titles[purpose], [f"Use this code to {what}. It expires in {minutes} minutes and works once.",
                                               "If you didn't request it, you can ignore this email; your account stays unchanged."], code=code)
