"""
Email notification service for sending OTP verification codes.

Uses Python standard library smtplib to support any standard SMTP provider
(Gmail, SendGrid, Amazon SES, Mailgun, Brevo, Postmark, or local SMTP).
Falls back cleanly to console output when SMTP is not configured.
"""

import smtplib
import ssl
from email.message import EmailMessage

from app.config import settings
from app.logging import get_logger

logger = get_logger("webhook_relay.email")


def send_otp_email(to_email: str, otp: str) -> bool:
    """
    Send a 6-digit verification code to the user's email address.

    Returns True if the email was sent via SMTP, False otherwise.
    """
    from_email = settings.smtp_from_email or settings.smtp_user or "noreply@webhookrelay.com"

    # If SMTP is not configured, log to console
    if not settings.smtp_host:
        if settings.app_env.lower() not in ("development", "dev", "test"):
            logger.error("SMTP is not configured; verification email cannot be sent")
            return False
        logger.info(
            "SMTP not configured. OTP generated for verification.",
            to_email=to_email,
            otp=otp,
        )
        print(
            f"\n======================================================\n"
            f"[AUTH OTP - EMAIL SIMULATION]\n"
            f"To: {to_email}\n"
            f"Verification Code: {otp} (expires in 10 minutes)\n"
            f"======================================================\n",
            flush=True,
        )
        return False

    msg = EmailMessage()
    msg["Subject"] = f"Your Webhook Relay Verification Code: {otp}"
    msg["From"] = from_email
    msg["To"] = to_email

    # Plain text alternative
    text_content = (
        f"Hello,\n\n"
        f"Your 6-digit verification code for Webhook Relay is:\n\n"
        f"  {otp}\n\n"
        f"This code will expire in 10 minutes.\n"
        f"If you did not request this registration, please disregard this email.\n\n"
        f"— The Webhook Relay Team"
    )
    msg.set_content(text_content)

    # HTML formatted alternative
    html_content = f"""
    <!DOCTYPE html>
    <html>
      <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f8fafc; margin: 0; padding: 40px 20px;">
        <div style="max-width: 500px; margin: 0 auto; background: #ffffff; border-radius: 16px; border: 1px solid #e2e8f0; padding: 32px; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.05);">
          <div style="text-align: center; margin-bottom: 24px;">
            <div style="display: inline-block; width: 44px; height: 44px; line-height: 44px; background: #4f46e5; color: #ffffff; border-radius: 12px; font-size: 22px; font-weight: bold;">⚡</div>
            <h2 style="color: #0f172a; margin: 12px 0 4px; font-size: 20px;">Verify Your Email</h2>
            <p style="color: #64748b; font-size: 14px; margin: 0;">Use the code below to complete your registration.</p>
          </div>
          
          <div style="background: #f1f5f9; border-radius: 12px; padding: 20px; text-align: center; margin: 24px 0;">
            <span style="font-family: monospace; font-size: 32px; font-weight: 700; letter-spacing: 8px; color: #4338ca;">{otp}</span>
          </div>

          <p style="color: #64748b; font-size: 13px; line-height: 1.5; margin: 0 0 16px;">
            ⏱ This code is valid for <strong>10 minutes</strong>. If you did not attempt to sign up for Webhook Relay, please ignore this email.
          </p>

          <hr style="border: none; border-top: 1px solid #f1f5f9; margin: 24px 0;" />
          <p style="color: #94a3b8; font-size: 11px; text-align: center; margin: 0;">
            Webhook Relay — High-Performance Distributed Delivery Infrastructure
          </p>
        </div>
      </body>
    </html>
    """
    msg.add_alternative(html_content, subtype="html")

    try:
        if settings.smtp_port == 465:
            # SSL directly
            context = ssl.create_default_context()
            with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=context, timeout=10) as server:
                if settings.smtp_user and settings.smtp_password:
                    server.login(settings.smtp_user, settings.smtp_password)
                server.send_message(msg)
        else:
            # STARTTLS (port 587 or 25)
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
                if settings.smtp_tls:
                    context = ssl.create_default_context()
                    server.starttls(context=context)
                if settings.smtp_user and settings.smtp_password:
                    server.login(settings.smtp_user, settings.smtp_password)
                server.send_message(msg)

        logger.info("OTP verification email sent successfully via SMTP", to_email=to_email)
        return True
    except Exception as exc:
        logger.error(
            "Failed to send verification email via SMTP",
            to_email=to_email,
            error=str(exc),
            exc_info=True,
        )
        return False

