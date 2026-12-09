"""Application emails with the tailored resume attached: saved to Gmail Drafts over IMAP, or sent over
SMTP when the user presses Send after reviewing the recipient, the email and the CV. Nothing is ever
sent without that click. Uses a Gmail App Password (GMAIL_ADDRESS / GMAIL_APP_PASSWORD in .env); Gmail
keeps a copy of every sent email in Sent.
"""
import imaplib
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from ..config import settings, tls_verify

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Addresses that appear in postings but are not for applications.
NOT_FOR_APPLICATIONS = ("privacy", "accommodation", "accessibility", "noreply", "no-reply", "donotreply",
                        "do-not-reply", "legal", "security", "abuse", "dpo", "gdpr", "compliance", "fraud")
APPLY_CONTEXT = ("resume", "cv", "apply", "application", "send your", "email your", "careers", "hiring",
                 "talent", "recruit", "jobs@")


def application_address(jd: str) -> str | None:
    """The address the posting asks applicants to write to, or None. Only accepted when the text
    around it talks about applying, so privacy/accommodation contacts are never picked."""
    for m in EMAIL_RE.finditer(jd or ""):
        addr = m.group(0).rstrip(".").lower()
        local = addr.split("@")[0]
        if any(bad in local for bad in NOT_FOR_APPLICATIONS):
            continue
        context = jd[max(0, m.start() - 150): m.end() + 80].lower()
        if any(word in context for word in APPLY_CONTEXT):
            return addr
    return None


def full_name(profile: dict) -> str:
    me = profile["personal"]
    return f"{me['first_name']} {me['last_name']}".strip()


def with_signature(profile: dict, text: str) -> str:
    """Email body text plus the sign-off and contact block (the model never writes these)."""
    me = profile["personal"]
    contact = " | ".join(x for x in (me.get("email"), me.get("phone")) if x)
    links = "\n".join(x for x in (me.get("linkedin"), me.get("github")) if x)
    return f"{text.strip()}\n\nBest regards,\n{full_name(profile)}\n{contact}\n{links}".rstrip() + "\n"


_SIGN_OFF = "\n\nBest regards,\n"


def resign(profile: dict, body: str) -> str:
    """A stored email body (text + the signature at drafting time) with today's signature, so a changed
    link or phone number is never sent from an old draft."""
    head, sep, _ = body.rpartition(_SIGN_OFF)
    return with_signature(profile, head if sep else body)


def compose(profile: dict, role_title: str, cover_note: str) -> tuple[str, str]:
    """(subject, body) of the application email shown for copying and used for Gmail drafts."""
    return f"Application for {role_title.strip()} - {full_name(profile)}", with_signature(profile, cover_note)


def recipient_problem(to: str) -> str | None:
    """Why `to` can't receive an application, or None if it can: one plain address, not a privacy/no-reply one."""
    to = (to or "").strip()
    if not EMAIL_RE.fullmatch(to):
        return "Enter one valid email address to send to"
    if any(bad in to.split("@")[0].lower() for bad in NOT_FOR_APPLICATIONS):
        return f"{to} doesn't look like an address for applications"
    return None


def text_message(profile: dict, subject: str, body: str, to: str | None) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((full_name(profile), settings.gmail_address))
    if to:
        msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=settings.gmail_address.split("@")[-1] or "localhost")
    msg.set_content(body)
    return msg


def build_message(profile: dict, role_title: str, company: str, cover_note: str, resume_pdf: str,
                  to: str | None) -> EmailMessage:
    subject, body = compose(profile, role_title, cover_note)
    msg = text_message(profile, subject, body, to)
    filename = re.sub(r"[^A-Za-z0-9]+", "_", f"{full_name(profile)} Resume").strip("_") + ".pdf"
    msg.add_attachment(Path(resume_pdf).read_bytes(), maintype="application", subtype="pdf", filename=filename)
    return msg


def _credentials() -> tuple[str, str, ssl.SSLContext]:
    if not (settings.gmail_address and settings.gmail_app_password):
        raise RuntimeError("Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env to use Gmail")
    verify = tls_verify()
    ctx = verify if isinstance(verify, ssl.SSLContext) else ssl.create_default_context()
    return settings.gmail_address, settings.gmail_app_password.replace(" ", ""), ctx


def send_message(msg: EmailMessage) -> None:
    """Send one reviewed email from the user's Gmail (only ever called from a Send button)."""
    if not msg["To"]:
        raise ValueError("No recipient")
    user, password, ctx = _credentials()
    with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=ctx, timeout=30) as smtp:
        smtp.login(user, password)
        refused = smtp.send_message(msg)
    if refused:
        raise RuntimeError(f"Gmail refused the recipient: {', '.join(refused)}")


def _drafts_folder(imap: imaplib.IMAP4) -> str:
    """Gmail's Drafts folder carries the \\Drafts flag; its name varies by account language."""
    status, folders = imap.list()
    for raw in folders or []:
        line = raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
        if "\\Drafts" in line:
            name = line.rsplit(' "/" ', 1)[-1].strip()
            return name if name.startswith('"') else f'"{name}"'
    return '"[Gmail]/Drafts"'


def save_draft(msg: EmailMessage) -> None:
    user, password, ctx = _credentials()
    with imaplib.IMAP4_SSL(settings.imap_host, ssl_context=ctx, timeout=30) as imap:
        imap.login(user, password)
        status, detail = imap.append(_drafts_folder(imap), r"(\Draft)",
                                     imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if status != "OK":
            raise RuntimeError(f"Gmail refused the draft: {detail}")
