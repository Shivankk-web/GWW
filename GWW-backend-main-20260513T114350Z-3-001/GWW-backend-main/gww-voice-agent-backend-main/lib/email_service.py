"""
SMTP Email Service using AWS SES.
Provides single and bulk email sending with CC support.
"""

import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Tuple, List, Dict
import os
import logging
from dotenv import load_dotenv


load_dotenv()

logger = logging.getLogger(__name__)


# SMTP Configuration
SMTP_HOST = os.getenv('SMTP_HOST', 'email-smtp.us-east-1.amazonaws.com')
SMTP_PORT = int(os.getenv('SMTP_PORT', '587'))
SMTP_USER = os.getenv('SMTP_USER')
SMTP_PASS = os.getenv('SMTP_PASS')
DEFAULT_FROM = os.getenv('DEFAULT_FROM', 'wtw@ca.lyzr.app')
DEFAULT_TO = os.getenv('DEFAULT_TO', 'saurabhg45@gmail.com')

# Always CC these addresses (can be overridden by env)
DEFAULT_CC = [
    email.strip() for email in os.getenv(
        'DEFAULT_CC', 'saurabhg45@gmail.com'
    ).split(',') if email.strip()
]


def send_email_smtp(
    subject: str,
    body: str,
    to_email: str = None,
    from_email: str = None,
    html_body: str = None,
    cc_emails: List[str] = None,
) -> Tuple[str, str]:
    """
    Send email using SMTP (AWS SES compatible)

    Returns (status, message): status in {"success","error"}
    """
    to_email = to_email or DEFAULT_TO
    from_email = from_email or DEFAULT_FROM
    cc_emails = cc_emails if cc_emails is not None else DEFAULT_CC

    # Build message
    msg = MIMEMultipart('alternative')
    msg['From'] = from_email
    msg['To'] = to_email
    if cc_emails:
        msg['Cc'] = ', '.join(cc_emails)
    msg['Subject'] = subject

    # Plain text part
    msg.attach(MIMEText(body, 'plain'))
    # Optional HTML part
    if html_body:
        msg.attach(MIMEText(html_body, 'html'))

    recipients = [to_email] + (cc_emails or [])

    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASS)
            response = server.sendmail(from_email, recipients, msg.as_string())
            logger.info(f"Email sent successfully to {to_email} (cc={cc_emails})")
            return ("success", str(response))

    except smtplib.SMTPAuthenticationError as e:
        logger.error(f"SMTP authentication failed: {str(e)}")
        return ("error", f"Authentication failed: {str(e)}")
    except smtplib.SMTPException as e:
        logger.error(f"SMTP error: {str(e)}")
        return ("error", f"SMTP error: {str(e)}")
    except Exception as e:
        logger.error(f"Unexpected error sending email: {str(e)}")
        return ("error", f"Unexpected error: {str(e)}")


def send_email_bulk(
    subject: str,
    body: str,
    recipients: List[str],
    from_email: str = None,
    html_body: str = None,
    cc_emails: List[str] = None,
) -> Dict:
    """
    Send email to multiple recipients (one message per recipient).
    CC list is included for each send as requested.
    """
    from_email = from_email or DEFAULT_FROM
    results = {
        "success": [],
        "failed": [],
        "total": len(recipients)
    }

    for recipient in recipients:
        status, response = send_email_smtp(
            subject=subject,
            body=body,
            to_email=recipient,
            from_email=from_email,
            html_body=html_body,
            cc_emails=cc_emails,
        )
        if status == "success":
            results["success"].append(recipient)
        else:
            results["failed"].append({"email": recipient, "error": response})

    return results


