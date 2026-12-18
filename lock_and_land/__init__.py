"""Lock & Land — local job search + application/recruiter assistant with human approval."""
__version__ = "0.7.1"

from . import legacy as _legacy

_legacy.import_env()  # old environment variable names still work (legacy.py)
