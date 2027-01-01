"""Transactional email delivery service for password resets.

Supports Resend HTTP API (recommended for serverless), SMTP, and a safe
development/testing console/outbox fallback. In production without an email
provider configured, delivery fails closed (returns ``(False, 'unconfigured')``).
"""

import json
import smtplib
import urllib.error
import urllib.request
from email.message import EmailMessage

from flask import current_app


def is_mail_configured(app_config=None) -> bool:
    """Return True when password reset delivery is available."""
    cfg = app_config if app_config is not None else current_app.config
    if cfg.get('RESEND_API_KEY') or cfg.get('SMTP_HOST'):
        return True
    try:
        return bool(current_app.debug or current_app.testing)
    except RuntimeError:
        return False


def send_password_reset_email(recipient_email: str, reset_url: str, username: str = '') -> tuple[bool, str]:
    """Send a password reset link out-of-band.

    Returns ``(delivered, provider_or_reason)``.
    """
    cfg = current_app.config
    subject = 'Reset your LearnHub password'
    greeting = f"Hi {username}," if username else "Hello,"
    text_body = (
        f"{greeting}\n\n"
        "We received a request to reset your LearnHub password. "
        "Click the link below to choose a new password (expires in 1 hour):\n\n"
        f"{reset_url}\n\n"
        "If you did not request this, you can safely ignore this email."
    )
    html_body = (
        f"<p>{greeting}</p>"
        "<p>We received a request to reset your LearnHub password. "
        "Click the link below to choose a new password (expires in 1 hour):</p>"
        f'<p><a href="{reset_url}">Reset your password</a></p>'
        "<p>If you did not request this, you can safely ignore this email.</p>"
    )

    resend_key = (cfg.get('RESEND_API_KEY') or '').strip()
    mail_from = (cfg.get('MAIL_FROM') or 'LearnHub <onboarding@resend.dev>').strip()

    if resend_key:
        payload = json.dumps({
            'from': mail_from,
            'to': [recipient_email],
            'subject': subject,
            'text': text_body,
            'html': html_body,
        }).encode('utf-8')
        req = urllib.request.Request(
            'https://api.resend.com/emails',
            data=payload,
            method='POST',
            headers={
                'Authorization': f'Bearer {resend_key}',
                'Content-Type': 'application/json',
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                if 200 <= resp.status < 300:
                    return True, 'resend'
                current_app.logger.warning("Resend email API returned status %s", resp.status)
                return False, 'resend_error'
        except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
            current_app.logger.warning("Resend password reset email failed: %s", exc)
            return False, 'resend_error'

    smtp_host = (cfg.get('SMTP_HOST') or '').strip()
    if smtp_host:
        smtp_port = int(cfg.get('SMTP_PORT') or 587)
        smtp_user = (cfg.get('SMTP_USER') or '').strip()
        smtp_password = cfg.get('SMTP_PASSWORD') or ''
        use_tls = bool(cfg.get('SMTP_USE_TLS', True))

        msg = EmailMessage()
        msg['Subject'] = subject
        msg['From'] = mail_from
        msg['To'] = recipient_email
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype='html')

        try:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
                if use_tls:
                    server.starttls()
                if smtp_user:
                    server.login(smtp_user, smtp_password)
                server.send_message(msg)
            return True, 'smtp'
        except (smtplib.SMTPException, OSError) as exc:
            current_app.logger.warning("SMTP password reset email failed: %s", exc)
            return False, 'smtp_error'

    if current_app.debug or current_app.testing:
        outbox = current_app.extensions.setdefault('outbox', [])
        outbox.append({
            'to': recipient_email,
            'subject': subject,
            'reset_url': reset_url,
        })
        if current_app.debug and not current_app.testing:
            current_app.logger.info("[DEV EMAIL] Password reset for %s: %s", recipient_email, reset_url)
        return True, 'console'

    current_app.logger.warning(
        "Password reset email not sent for %s: no email provider configured in production.",
        recipient_email,
    )
    return False, 'unconfigured'
