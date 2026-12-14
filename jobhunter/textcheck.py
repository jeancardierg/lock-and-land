"""Simple text checks written without backtracking regexes.

Code scanning, 14 Dec 2026 (py/polynomial-redos): patterns like [^@\\s]+@[^@\\s]+\\.[a-z]{2,} take time that grows with
the square of the input on odd text, so a long paste could freeze a page. These do the same checks in linear time."""
from __future__ import annotations

MAX_EMAIL = 254  # the longest address SMTP allows


def is_email(s: str, forbid: str = "") -> bool:
    """name@domain.tld with no spaces, one @, a letters-only TLD of 2+ (any case) and none of the forbid characters."""
    s = str(s or "")
    if not s or len(s) > MAX_EMAIL or s.count("@") != 1 or any(c.isspace() or c in forbid for c in s):
        return False
    local, domain = s.split("@")
    host, dot, tld = domain.rpartition(".")
    return bool(local and host and dot and len(tld) >= 2 and tld.isascii() and tld.isalpha())
