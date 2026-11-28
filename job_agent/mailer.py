import smtplib
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

from .config import ROOT, Config


def attachments_for(cfg: Config, tailored_pdf: Path) -> list[Path]:
    """Which resume file(s) go on the email, per `applying.attach`: tailored | original | both."""
    mode = (cfg.get("applying.attach", "tailored") or "tailored").lower()
    original = cfg.get("applying.original_resume")
    original_path = (ROOT / original) if original else None
    if mode in ("original", "both"):
        if not original_path or not original_path.exists():
            raise RuntimeError(f"applying.attach is '{mode}' but original_resume not found: {original_path}")
    if mode == "original":
        return [original_path]
    if mode == "both":
        return [tailored_pdf, original_path]
    return [tailored_pdf]


def send_application(cfg: Config, to: str, subject: str, body: str, attachments: list[Path]) -> None:
    if not (cfg.gmail_address and cfg.gmail_app_password):
        raise RuntimeError("GMAIL_ADDRESS / GMAIL_APP_PASSWORD not set in .env")
    msg = EmailMessage()
    msg["From"] = formataddr((str(cfg.get("candidate.name", "") or ""), cfg.gmail_address))  # quotes "Rao, Asha"
    msg["To"] = to
    msg["Subject"] = " ".join((subject or "").split())  # a line break in a header makes the send fail
    if cfg.get("applying.bcc_yourself", True):
        msg["Bcc"] = cfg.gmail_address
    msg.set_content(body)
    for pdf in attachments:
        msg.add_attachment(pdf.read_bytes(), maintype="application", subtype="pdf", filename=pdf.name)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as smtp:
        smtp.login(cfg.gmail_address, cfg.gmail_app_password)
        smtp.send_message(msg)


def check_gmail(cfg: Config, out=print) -> bool:
    """Log in over IMAP and SMTP and count LinkedIn and Indeed alerts. Reads only; sends nothing. True if both work."""
    import imaplib
    import socket

    from .sources import indeed_alerts, linkedin_alerts

    if not (cfg.gmail_address and cfg.gmail_app_password):
        out("GMAIL_ADDRESS / GMAIL_APP_PASSWORD are not set in .env")
        return False
    out(f"Account: {cfg.gmail_address}")
    previous_timeout = socket.getdefaulttimeout()
    socket.setdefaulttimeout(30)
    try:
        return _check_gmail(cfg, out, imaplib, {"LinkedIn": linkedin_alerts.ALERT_SENDERS,
                                                 "Indeed": indeed_alerts.ALERT_SENDERS})
    finally:
        socket.setdefaulttimeout(previous_timeout)


def _check_gmail(cfg: Config, out, imaplib, alert_senders: dict[str, list[str]]) -> bool:
    ok = True
    try:
        imap = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30)
        imap.login(cfg.gmail_address, cfg.gmail_app_password)
        imap.select("INBOX", readonly=True)
        counts = []
        for name, senders in alert_senders.items():
            query = f'"from:({" OR ".join(senders)}) newer_than:14d"'
            _, data = imap.search(None, "X-GM-RAW", query)
            counts.append(f"{len(data[0].split())} {name}")
        out(f"  IMAP (reading)  OK: {', '.join(counts)} job-alert emails in the last 14 days")
        imap.logout()
    except Exception as e:
        ok = False
        out(f"  IMAP (reading)  FAILED: {e}\n    Check the app password, and that IMAP is on in Gmail settings.")
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
            smtp.login(cfg.gmail_address, cfg.gmail_app_password)
        out("  SMTP (sending)  OK: login works (nothing was sent)")
    except Exception as e:
        ok = False
        out(f"  SMTP (sending)  FAILED: {e}")
    return ok
