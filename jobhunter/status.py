"""Gmail sign-in status (when you signed in, when Google's 7-day testing limit runs out)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .config import DATA

GMAIL_AUTH_AT = DATA / "gmail_auth_at.txt"
TESTING_DAYS = 7  # Google expires refresh tokens after 7 days while the OAuth app is in "Testing"


def mark_gmail_auth() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    GMAIL_AUTH_AT.write_text(datetime.now(timezone.utc).isoformat(timespec="seconds"), encoding="utf-8")


def gmail_status(cfg: dict) -> dict:
    """{'state': 'missing'|'ok'|'expiring'|'expired', 'authorised_at': dt|None, 'expires_at': dt|None}"""
    if (cfg.get("mail") or {}).get("backend") == "imap":
        from .config import env
        st = "ok" if env("GMAIL_APP_PASSWORD") else "missing"
        return {"state": st, "authorised_at": None, "expires_at": None, "backend": "imap"}
    from . import secrets
    if not secrets.get("GMAIL_TOKEN"):
        return {"state": "missing", "authorised_at": None, "expires_at": None}
    if GMAIL_AUTH_AT.exists():
        at = datetime.fromisoformat(GMAIL_AUTH_AT.read_text(encoding="utf-8").strip())
    else:  # imported token, sign-in date unknown: assume now and let the live check correct it
        at = datetime.now(timezone.utc)
    if not cfg.get("gmail", {}).get("testing_mode", True):
        return {"state": "ok", "authorised_at": at, "expires_at": None}
    exp = at + timedelta(days=TESTING_DAYS)
    left = exp - datetime.now(timezone.utc)
    state = "expired" if left.total_seconds() <= 0 else "expiring" if left < timedelta(days=2) else "ok"
    return {"state": state, "authorised_at": at, "expires_at": exp}
