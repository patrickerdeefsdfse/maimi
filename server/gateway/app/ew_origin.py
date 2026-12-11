"""Site-managed origins shared by the read adapters and optional health checks."""
import os
from urllib.parse import urlsplit


ORIGIN_VARIABLES = {
    "material-selection": "MAIMI_EW_MATERIAL_ORIGIN",
    "enterprise-knowledge": "MAIMI_EW_KB_ORIGIN",
}


def origin_for(skill: str) -> str | None:
    value = os.environ.get(ORIGIN_VARIABLES[skill], "")
    if not value:
        return None
    if any(ch.isspace() or ord(ch) < 32 for ch in value) or any(ch in value for ch in "\\?#@%"):
        raise ValueError("invalid_ew_origin")
    url = urlsplit(value)
    if url.scheme not in {"http", "https"} or not url.hostname or url.path not in {"", "/"}:
        raise ValueError("invalid_ew_origin")
    if url.port == 0:  # Accessing port also rejects malformed or out-of-range ports.
        raise ValueError("invalid_ew_origin")
    return f"{url.scheme}://{url.netloc}"
