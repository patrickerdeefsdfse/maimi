"""Classify verified TLS failures without logging hostnames, request data or exception text."""
import ssl
import time


def certificate_failure(exc):
    # httpx and httpcore wrap the TLS exception. Inspect typed causes only.
    seen = set()
    while isinstance(exc, BaseException) and id(exc) not in seen and len(seen) < 12:
        if isinstance(exc, ssl.SSLCertVerificationError):
            return "expired" if getattr(exc, "verify_code", None) == 10 else "invalid"
        seen.add(id(exc))
        exc = exc.__cause__ if exc.__cause__ is not None else exc.__context__
    return None

# Only the verified login origin and certificate status are shared. No employee
# data or credentials enter this advisory cache. Calls still verify TLS afresh.
_login_issue = None


def observe_login(origin, reason):
    global _login_issue
    entry = _login_issue
    if reason in ("expired", "invalid"):
        _login_issue = (origin, reason, time.monotonic() + 60)
    elif entry and entry[0] == origin:
        _login_issue = None


def recent_login_issue(origin):
    entry = _login_issue
    if entry and entry[0] == origin and time.monotonic() < entry[2]:
        return entry[1]
    return None
