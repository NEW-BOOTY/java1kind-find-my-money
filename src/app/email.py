"""Transactional email helper for FIND MY MONEY.

Sends password-reset links and team invitation links via SMTP.
When FMM_SMTP_HOST is not configured the send is skipped and the link is
returned to the caller so an admin can share it out-of-band (useful for
self-hosted / pilot deployments without an email server).

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from typing import Optional

from . import config

logger = logging.getLogger("fmm.email")


def _send(to: str, subject: str, body_text: str, body_html: str) -> bool:
    """Attempt SMTP send. Returns True on success, False on failure."""
    if not config.SMTP_HOST:
        logger.info("fmm.email.skipped (no SMTP_HOST configured)", extra={"to": to, "subject": subject})
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = config.SMTP_FROM
    msg["To"] = to
    msg.set_content(body_text)
    msg.add_alternative(body_html, subtype="html")
    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=10) as s:
            s.ehlo()
            s.starttls()
            if config.SMTP_USER:
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.send_message(msg)
        logger.info("fmm.email.sent", extra={"to": to, "subject": subject})
        return True
    except Exception as exc:
        logger.error("fmm.email.failed", extra={"to": to, "error": str(exc)})
        return False


def send_password_reset(to: str, token: str) -> tuple[bool, str]:
    """Send a password-reset email. Returns (sent, link)."""
    link = f"{config.APP_BASE_URL}/reset-password?token={token}"
    subject = "Reset your FIND MY MONEY password"
    body_text = (
        f"Hi,\n\nSomeone requested a password reset for {to}.\n\n"
        f"Click the link below to set a new password (valid for 30 minutes):\n{link}\n\n"
        "If you did not request this, you can safely ignore this email.\n\n"
        "— FIND MY MONEY™ / JAVA1KIND™"
    )
    body_html = f"""<!DOCTYPE html><html><body style="font-family:sans-serif;max-width:540px;margin:40px auto">
<h2 style="color:#0b7a6e">FIND MY MONEY™</h2>
<p>Someone requested a password reset for <strong>{to}</strong>.</p>
<p>Click the button below to set a new password. This link expires in <strong>30 minutes</strong>.</p>
<p><a href="{link}" style="display:inline-block;background:#0b7a6e;color:#fff;padding:12px 24px;
border-radius:8px;text-decoration:none;font-weight:700">Reset my password</a></p>
<p style="color:#667085;font-size:13px">If you did not request this, you can safely ignore this email.
The link will expire automatically.</p>
<p style="color:#667085;font-size:13px">— FIND MY MONEY™ / JAVA1KIND™</p>
</body></html>"""
    sent = _send(to, subject, body_text, body_html)
    return sent, link


def send_invitation(to: str, invited_by: str, org_name: str, token: str) -> tuple[bool, str]:
    """Send a team invitation email. Returns (sent, link)."""
    link = f"{config.APP_BASE_URL}/accept-invite?token={token}"
    subject = f"You've been invited to join {org_name} on FIND MY MONEY"
    body_text = (
        f"Hi,\n\n{invited_by} has invited you to join {org_name} on FIND MY MONEY™.\n\n"
        f"Click the link below to accept (valid for 7 days):\n{link}\n\n"
        "— FIND MY MONEY™ / JAVA1KIND™"
    )
    body_html = f"""<!DOCTYPE html><html><body style="font-family:sans-serif;max-width:540px;margin:40px auto">
<h2 style="color:#0b7a6e">FIND MY MONEY™</h2>
<p><strong>{invited_by}</strong> has invited you to join <strong>{org_name}</strong>.</p>
<p>Click the button below to accept the invitation. This link expires in <strong>7 days</strong>.</p>
<p><a href="{link}" style="display:inline-block;background:#0b7a6e;color:#fff;padding:12px 24px;
border-radius:8px;text-decoration:none;font-weight:700">Accept invitation</a></p>
<p style="color:#667085;font-size:13px">— FIND MY MONEY™ / JAVA1KIND™</p>
</body></html>"""
    sent = _send(to, subject, body_text, body_html)
    return sent, link
