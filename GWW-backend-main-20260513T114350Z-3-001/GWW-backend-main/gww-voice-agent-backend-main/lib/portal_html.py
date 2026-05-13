portal_html = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>GWW Customer Portal</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <style>
    body, table, td, a { text-size-adjust:100%; }
    table, td { border-collapse:collapse; }
    img { display:block; }

    body {
      margin:0;
      padding:0;
      width:100% !important;
      background-color:#f4f6f8;
      font-family:"Helvetica Neue", Arial, sans-serif;
    }

    a { color:#0066cc; text-decoration:none; }

    @media screen and (max-width:600px) {
      .container { width:100% !important; padding:16px !important; }
      .hero { padding:24px !important; }
      .center { text-align:center !important; }
    }
  </style>
</head>
<body style="background-color:#f4f6f8; margin:0; padding:0;">
  <table width="100%" cellpadding="0" cellspacing="0" role="presentation">
    <tr>
      <td align="center" style="padding:28px 16px;">
        <table class="container" width="600" cellpadding="0" cellspacing="0" role="presentation" style="width:600px; background:#ffffff; border-radius:10px; overflow:hidden;">
          <!-- Header -->
          <tr>
            <td style="padding:20px 24px;">
              <img src="$logo_url" alt="GWW" width="140" style="border:0;">
            </td>
          </tr>
          <!-- Hero -->
          <tr>
            <td class="hero" style="padding:32px;">
              <h1 style="margin:0 0 8px; font-size:20px; font-weight:600; color:#111827;">
                Hello $customer_name,
              </h1>
              <p style="margin:0 0 20px; color:#4b5563; font-size:15px; line-height:1.5;">
                We received a request to access your Greater Western Water account. Use the button below to continue to your account dashboard.
              </p>
              <table role="presentation" cellpadding="0" cellspacing="0" style="margin-top:18px;">
                <tr>
                  <td align="center">
                    <a href="$action_link" style="display:inline-block; padding:12px 22px; border-radius:8px; background:#0066cc; color:#ffffff; font-weight:600; font-size:15px;">
                      $primary_action
                    </a>
                  </td>
                </tr>
              </table>
              <p style="margin-top:18px; color:#6b7280; font-size:13px;">
                If the button doesn't work, copy and paste this link into your browser:<br>
                <a href="$action_link" style="color:#0b5ed7;">$action_link</a>
              </p>
            </td>
          </tr>
          <!-- Footer -->
          <tr>
            <td style="padding:18px 32px; border-top:1px solid #eef2f6; background:#ffffff;">
              <p style="margin:0 0 10px; color:#4b5563; font-size:14px;">
                Need help? Contact <a href="mailto:$support_email">$support_email</a>.
              </p>
              <p style="margin:0; background:#f8fafc; padding:12px; border-radius:8px; color:#6b7280; font-size:13px;">
                <strong style="color:#111827;">Security tip:</strong> We will never ask for your full password via email.
              </p>
              <p style="margin-top:14px; font-size:12px; color:#9aa0a6;">
                © $year Greater Western Water
              </p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>

"""

from string import Template
from datetime import datetime

def get_portal_html(customer_name: str) -> str:
    t = Template(portal_html)
    return t.substitute(
        customer_name=customer_name,
        action_link="https://route.gww.com.au/account-log-in",
        primary_action="Log in to your account",
        support_email="support@gww.com.au",
        logo_url="https://route.gww.com.au/logo.png",
        year=datetime.now().year,
    )
