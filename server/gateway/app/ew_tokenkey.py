"""Employee-initiated material reads. No EW registration, shared identity or KB access."""
import math
import os
import re
import time

from . import iam_oauth
from .ew_readonly import MATERIAL, EwFailure, valid_personal_key


SETTING = "MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HTTPS = re.compile(rf"https://((?:{_LABEL}\.)+[a-z]{{2,63}})(?::443)?/?", re.ASCII)


def enabled(source):
    return source == MATERIAL and bool(os.getenv(SETTING))


def origin():
    # Only the deployment can select the destination. The legacy EW origin may be HTTP.
    match = _HTTPS.fullmatch(os.getenv(SETTING, ""))
    if (not match or len(match[1]) > 253 or match[1].endswith(".localhost")
            or os.getenv("IAM_IDENTITY_MODE") != "sso_tokenkey"):
        raise EwFailure("ew_configuration_missing")
    return "https://" + match[1]


def require_identity(data, owner):
    # EW has returned both data.username and data.user.username. Reject conflicts.
    if not isinstance(data, dict):
        raise EwFailure("ew_login_unverified")
    records = [data] if "username" in data else []
    if "user" in data:
        records.append(data["user"])
    if not records:
        raise EwFailure("ew_login_unverified")
    for record in records:
        name = record.get("username") if isinstance(record, dict) else None
        if not isinstance(name, str) or not name.isascii() or name != owner:
            raise EwFailure("ew_login_unverified")


class MaterialLogin:
    """Single invocation, tied to its original actor, skill, session and target."""

    def __init__(self, actor, validator, check_access):
        self.origin = origin()
        self.actor = actor
        self.validator = validator
        self.check_access = check_access
        self.owner = actor.user_no
        if (not callable(validator) or not getattr(actor, "auth_session_id", None)
                or self.owner != getattr(actor, "account_no", None)):
            raise EwFailure("ew_login_expired")

    async def authorize(self):
        try:
            if await self.validator(self.actor) != self.actor:
                raise EwFailure("ew_login_expired")
        except iam_oauth.IAMFailure:
            raise EwFailure("ew_login_expired") from None
        await self.check_access()
        if self.origin != origin():
            raise EwFailure("ew_access_denied")

    async def credential(self):
        await self.authorize()
        try:
            personal = await iam_oauth._with_service(lambda service: service.personal_model_credential(
                self.actor.auth_session_id, self.owner, self.actor.account_no))
        except iam_oauth.IAMFailure as exc:
            raise EwFailure("ew_login_expired" if exc.status in (401, 403) else "ew_unavailable") from None
        if (personal.user_no != self.owner or not valid_personal_key(personal.api_key)
                or type(personal.expires_at) not in (float, int) or not math.isfinite(personal.expires_at)
                or personal.expires_at <= time.time()):
            raise EwFailure("ew_login_expired")
        # IAM I/O may race logout, a policy change or an administrator revoking this grant.
        await self.authorize()
        return personal

    async def verify(self, reader):
        try:
            identity = await reader.fetch("GET", "auth/me")
        except EwFailure as exc:
            if exc.code in {"ew_user_key_invalid", "ew_access_denied", "ew_not_found", "ew_auth_failed"}:
                raise EwFailure("ew_login_unverified") from None
            raise
        require_identity(identity, self.owner)
        await self.authorize()
