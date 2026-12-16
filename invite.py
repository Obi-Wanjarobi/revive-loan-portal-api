"""
Automatic client-portal invite (Boss 2026-12-15).

When Pulse CRM starts an application it pushes the loan here (/internal/loans/upsert). The FIRST time a loan
number arrives, the borrower is emailed their portal invite - no separate step for anyone.

Rules (one invite per loan, ever, unless staff ask for a resend):
  - only when the loan row is NEW in this push (a re-sync of existing loans never emails anyone);
  - only active stages (Application / Processing ...) - never Funded, Withdrawn or On Hold;
  - LN-xxxx test loans, names containing "test", invalid and internal (@myrevivecapital / @myreviveholdings) addresses are skipped;
  - the email carries the portal link and the loan number - never a password; the borrower sets their own on the portal;
  - sent from Jay's mailbox through Microsoft Graph (same sender as campaign.py), saved in Sent Items;
  - every attempt is recorded in portal_invites (sent / failed / skipped + why) - GET /internal/loans/{n}/invite shows it.

Railway variables (optional): PORTAL_AUTO_INVITE=off pauses automatic invites. CAMPAIGN_FROM = sender mailbox.
This is a transactional message about the borrower's own application, not marketing - no campaign approval gate.
"""
import html, os, re, threading

import models
from database import SessionLocal

PORTAL = "https://revivecapclientportal.com"
SUBJECT = "Your Revive Capital client portal is ready"
ACTIVE = {"", "application", "processing", "underwriting", "conditions", "clear to close"}
_EMAIL_OK = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)
_INTERNAL = re.compile(r"@(myrevivecapital|myreviveholdings)\.com$", re.I)


def enabled():
    return os.environ.get("PORTAL_AUTO_INVITE", "on").strip().lower() not in ("off", "0", "no", "false")


def skip_reason(loan):
    """None when this loan's borrower may be invited, else the reason in plain words."""
    email = (loan.borrower_email or "").strip()
    if not _EMAIL_OK.match(email):
        return "no valid borrower email"
    if _INTERNAL.search(email):
        return "internal email address"
    if re.match(r"^LN-", loan.loan_number or "", re.I) or re.search(r"\btest\b", loan.borrower_name or "", re.I):
        return "test loan"
    if (loan.stage or "").strip().lower() not in ACTIVE:
        return f"stage is {loan.stage}"
    return None


def body_html(loan):
    first = html.escape((loan.borrower_name or "").strip().split(" ")[0] or "there")
    num, email = html.escape(loan.loan_number or ""), html.escape((loan.borrower_email or "").strip().lower())
    addr = html.escape(loan.property_address or "")
    font = "font-family:Arial,Helvetica,sans-serif;"
    return f"""<!doctype html><html><body style="margin:0;background:#F4F6FA;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#F4F6FA;"><tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px;background:#FFFFFF;border-radius:10px;">
<tr><td style="padding:26px 28px 6px;{font}font-size:20px;font-weight:bold;color:#14233B;">Revive Capital</td></tr>
<tr><td style="padding:6px 28px 4px;{font}font-size:15px;line-height:1.6;color:#1B2A4A;">
<p>Hi {first},</p>
<p>We&rsquo;ve started your loan application{(' for ' + addr) if addr else ''}. Your client portal is ready. It is where you upload documents and follow your loan step by step.</p>
<p style="margin:22px 0;"><a href="{PORTAL}" style="display:inline-block;background:#1B3A6B;color:#FFFFFF;padding:12px 22px;border-radius:8px;text-decoration:none;font-weight:bold;">Open your client portal</a></p>
<p><b>To set it up (about one minute):</b></p>
<ol style="padding-left:20px;margin:6px 0 14px;">
<li>Open the portal and choose <b>Create account</b>.</li>
<li>Enter your loan number: <b>{num}</b></li>
<li>Enter this email address: <b>{email}</b></li>
<li>Choose your own password.</li>
</ol>
<p>Anything you upload there goes straight to your loan file. We will never ask for your password.</p>
<p>Questions? Call us at 949-735-0829 or reply to this email.</p>
<p>&mdash; Jay Turner, Revive Capital</p>
</td></tr>
<tr><td style="padding:14px 28px 22px;{font}font-size:11px;line-height:1.5;color:#8A94A6;">Revive Capital LLC &middot; 400 Spectrum Center Dr, Suite 1900, Irvine, CA 92618 &middot; Equal Housing Opportunity.
This message is about your loan application. This is not a commitment to lend.</td></tr>
</table></td></tr></table></body></html>"""


def _deliver(loan_number, to_email, body, sender):
    """Runs after the web request has answered. Records sent / failed on the invite row."""
    db = SessionLocal()
    try:
        row = db.query(models.PortalInvite).filter(models.PortalInvite.loan_number == loan_number).first()
        try:
            sender(to_email, SUBJECT, body)
            status, detail = "sent", None
        except Exception as e:  # recorded, never raised: the loan push must not fail because mail did
            status, detail = "failed", str(e)[:300]
        if row:
            row.status, row.detail = status, detail
            db.commit()
    finally:
        db.close()


def invite(db, loan, force=False, sender=None, background=True):
    """Invite this loan's borrower once. Returns {"status": sent|queued|skipped|already, "reason": ...}."""
    if sender is None:
        import campaign
        sender = campaign.send_one
    why = skip_reason(loan)
    if why:
        return {"status": "skipped", "reason": why}
    if db.query(models.Borrower).filter(models.Borrower.loan_id == loan.id).first():
        return {"status": "skipped", "reason": "borrower already has a portal account"}
    row = db.query(models.PortalInvite).filter(models.PortalInvite.loan_number == loan.loan_number).first()
    if row and row.status in ("sent", "queued") and not force:
        return {"status": "already", "reason": f"invite {row.status}"}
    email = loan.borrower_email.strip().lower()
    if not row:
        row = models.PortalInvite(loan_number=loan.loan_number)
        db.add(row)
    row.email, row.status, row.detail = email, "queued", None
    db.commit()
    body = body_html(loan)
    if background:
        threading.Thread(target=_deliver, args=(loan.loan_number, email, body, sender), daemon=True).start()
        return {"status": "queued"}
    _deliver(loan.loan_number, email, body, sender)
    db.expire_all()
    row = db.query(models.PortalInvite).filter(models.PortalInvite.loan_number == loan.loan_number).first()
    return {"status": row.status, **({"reason": row.detail} if row.detail else {})}


def on_new_loan(db, loan):
    """Called by /internal/loans/upsert only when the loan number is new."""
    if not enabled():
        return {"status": "skipped", "reason": "automatic invites are paused (PORTAL_AUTO_INVITE=off)"}
    return invite(db, loan)


def status(db, loan_number):
    row = db.query(models.PortalInvite).filter(models.PortalInvite.loan_number == loan_number).first()
    return {"loan_number": loan_number, "invite": None if not row else
            {"status": row.status, "email": row.email, "detail": row.detail, "at": row.updated_at.isoformat() if row.updated_at else None}}
