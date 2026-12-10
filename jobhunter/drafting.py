"""File names for what the app writes about a job. Generation itself lives in grounding.py (fact-ID letters + validator)."""
from __future__ import annotations

import re


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:60] or "job"
