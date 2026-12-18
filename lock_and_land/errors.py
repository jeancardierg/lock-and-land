"""Plain words for an error that a page shows, never the error's own text.

Code scanning, 14 Dec 2026 (py/stack-trace-exposure): requests puts the full URL, query string included, in its error
text, so showing str(e) on the Configuration page could show an API key (Adzuna sends app_key in the query). Pages get
a short message built from the error's type and HTTP status instead; the full error still goes to the log, whose
filter hides secrets (secrets.RedactFilter)."""
from __future__ import annotations


def one_line(value) -> str:
    """Text from outside (a tool name, a path, a backup name) made safe for one log line: a line break in it could
    otherwise write a fake log line (code scanning py/log-injection, 14 Dec 2026). The logs are the audit trail."""
    return str(value).replace("\r", "\\r").replace("\n", "\\n")


class UserError(Exception):
    """An error whose message was written for the person (a refusal, a check that failed): pages show .text."""

    def __init__(self, text: object = "") -> None:
        super().__init__(text)
        self.text = str(text)


def user_text(e: BaseException) -> str:
    """The message written for the person, or plain words for any other error."""
    return e.text if isinstance(e, UserError) else describe(e)


def describe(e: BaseException) -> str:
    """'answered 500', 'timed out', 'could not connect'... from the error's type and status, never its text."""
    try:
        import requests
        if isinstance(e, requests.exceptions.HTTPError):
            code = getattr(getattr(e, "response", None), "status_code", None)
            return f"the service answered HTTP {int(code)}" if code else "the service answered with an error"
        if isinstance(e, requests.exceptions.ProxyError):
            return "the proxy refused the connection"
        if isinstance(e, requests.exceptions.SSLError):
            return "the secure connection failed (antivirus or company network inspecting HTTPS?)"
        if isinstance(e, requests.exceptions.Timeout):
            return "the service did not answer in time"
        if isinstance(e, requests.exceptions.ConnectionError):
            return "could not connect (internet, firewall or VPN?)"
    except ImportError:  # pragma: no cover - requests ships with the app
        pass
    if isinstance(e, TimeoutError):
        return "timed out"
    if isinstance(e, PermissionError):
        return "no permission"
    if isinstance(e, FileNotFoundError):
        return "file not found"
    return f"unexpected error ({type(e).__name__})"
