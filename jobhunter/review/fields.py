"""Reading fields from a request body. The page always sends the right types; anything else (a script, an old page,
a typo in a hand-made request) gets a 400 that names the field instead of a bare 500 from deep inside a route."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from ..i18n import t as tr


def text(body: dict, key: str, default: str = "") -> str:
    """A text field: missing or null is the default, anything but text is refused."""
    v = body.get(key)
    if v is None:
        return default
    if not isinstance(v, str):
        raise HTTPException(400, tr("{field} must be text", field=key))
    return v


def obj(body: dict, key: str) -> dict:
    """A group of fields ({...}): missing or null is empty, anything else is refused."""
    v = body.get(key)
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise HTTPException(400, tr("{field} must be a group of fields", field=key))
    return v


def text_or_list(body: dict, key: str) -> Any:
    """A list of values, or one text with them separated by commas or lines."""
    v = body.get(key)
    if v is not None and not isinstance(v, (str, list)):
        raise HTTPException(400, tr("{field} must be text or a list", field=key))
    return v


def number(body: dict, key: str) -> Any:
    """A whole number (or text holding one); missing, null or empty is left to the route's default."""
    v = body.get(key)
    if v in (None, ""):
        return v
    try:
        if isinstance(v, bool):
            raise TypeError
        int(v)
    except (TypeError, ValueError):
        raise HTTPException(400, tr("{field} must be a number", field=key))
    return v
