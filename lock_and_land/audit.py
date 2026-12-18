"""Security event lines in lock-and-land.log: one fixed "security: ..." line for each sensitive action, so after a
problem you can see when the recovery key was shown, a backup exported or restored, the data folder changed, an
email application sent, an AI assistant approved or everything deleted (ISO 27001 8.15, CIS 8.2).

Lines never hold a secret, a key or an email address (addresses become [email]); the log's redact filter runs
too. They stay on this computer like the rest of the log.
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger("lock_and_land.security")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def event(name: str, detail: str = "") -> str:
    """Log one security event. Returns the line (for tests)."""
    line = f"security: {name}" + (f" ({detail})" if detail else "")
    line = _EMAIL.sub("[email]", line.replace("\n", " "))[:300]
    log.info(line)
    return line
