"""Application-owned desktop handoff. This is not IAM-provided PKCE.

The system browser completes confidential-client IAM OAuth on the server. A
desktop proves possession of its in-memory verifier before receiving a short
application credential. IAM secrets and provider tokens never reach the app.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import ipaddress
from html import escape
import json
import os
import re
import secrets
import time
from typing import Any
from urllib.parse import urlencode, parse_qs
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import iam_oauth as iam

PREFIX = "/v1/desktop/auth"
PUBLIC_PATHS = frozenset(PREFIX + suffix for suffix in ("/start", "/authorize", "/confirm", "/exchange", "/session", "/renew", "/logout"))
CONFIRM_COOKIE = "megmeet_desktop_confirm"
BEARER_SCOPES = ("/v1/plugins/", "/v1/personal-cloud/", "/v1/personal-model/", "/v1/connectors/", "/v1/office/", "/v1/storage/", PREFIX + "/")
CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")
VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
TOKEN = re.compile(r"^mdt_[A-Za-z0-9_-]{43}$")
HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache", "Referrer-Policy": "no-referrer"}


@dataclass(frozen=True)
class TrustedActor:
    user_no: str
    account_no: str
    display_name: str
    organization_codes: tuple[str, ...]
    auth_session_id: str = field(repr=False)  # Server-only; never serialize directly.
    network_mode: str = field(default='public', repr=False)
    task_network_mode: str = field(default='public', repr=False)
    task_session_id: str | None = field(default=None,repr=False)

    def public(self) -> dict[str, Any]:
        return {"user_no": self.user_no, "account_no": self.account_no,
                "display_name": self.display_name, "organization_codes": list(self.organization_codes)}

    def platform(self) -> dict[str, Any]:
        return {**self.public(), "auth_provider": "iam_direct",
                "organization_code": self.organization_codes[0] if len(self.organization_codes) == 1 else ""}


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def verification_code(flow: str) -> str:
    code = _hash(flow)[:8].upper()
    return code[:4] + "-" + code[4:]


def desktop_signin_page(confirmation: str | None = None, code: str = "") -> HTMLResponse:
    title = "确认桌面登录" if confirmation is not None else "登录完成"
    if confirmation is not None:
        content = (
            '<p>请与麦米桌面应用中显示的验证码核对。</p>'
            f'<div class="mm-code" aria-label="桌面验证码">{escape(code)}</div>'
            f'<form method="post" action="{PREFIX}/confirm">'
            f'<input type="hidden" name="confirmation" value="{escape(confirmation, quote=True)}">'
            '<button type="submit">确认登录这台桌面</button></form>'
            '<p class="mm-caution">仅在两处验证码一致且登录由你本人发起时确认。</p>'
        )
    else:
        content = '<p>请返回麦米办公助手继续工作。此浏览器页面可以关闭。</p>'
    html = (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<link rel="stylesheet" href="/maimi/plugins/assets/entry.css">'
        f'<title>{title} · 麦米办公助手</title></head><body class="mm-auth">'
        '<header><strong>MEGMEET</strong><span>麦米办公助手</span></header><main>'
        '<span class="auth-symbol" aria-hidden="true"></span>'
        f'<h1>{title}</h1>{content}</main></body></html>'
    )
    headers = {**HEADERS, "Content-Security-Policy":
               "default-src 'none'; style-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action " +
               ("'self'" if confirmation is not None else "'none'")}
    if confirmation is not None:
        # Chromium form POST needs the origin; never include the OAuth callback path.
        headers["Referrer-Policy"] = "strict-origin"
    return HTMLResponse(html, headers=headers)


def proof_challenge(verifier: str) -> str:
    if not VERIFIER.fullmatch(verifier):
        raise iam.IAMFailure(400, "desktop_invalid_proof")
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()


def _instance(value: str) -> str:
    try:
        if str(uuid.UUID(value)) != value or uuid.UUID(value).version != 4:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise iam.IAMFailure(400, "desktop_invalid_instance") from None
    return value


def _lifetime() -> int:
    try:
        result = int(os.getenv("DESKTOP_APP_TOKEN_TTL_SECONDS", "900"))
        if not 60 <= result <= 900:
            raise ValueError()
        return result
    except ValueError:
        raise iam.IAMFailure(503, "desktop_configuration_unavailable") from None


def _address(value: str) -> str:
    if not isinstance(value, str) or not value or '%' in value or len(value) > 45:
        raise ValueError()
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.is_multicast or address.is_unspecified:
        raise ValueError()
    return str(address)


def _entry_peers(value: str) -> frozenset[str]:
    """Accept only exact HAProxy addresses supplied by the site at startup."""
    if not value.strip():
        return frozenset()
    try:
        members = value.split(",")
        peers = frozenset(_address(addr.strip()) for addr in members)
        if len(peers) != len(members) or len(peers) > 2:
            raise ValueError()
        return peers
    except ValueError:
        raise ValueError("Invalid MAIMI_ENTRY_PEERS configuration") from None


# A forwarded client can add a budget only. The transport peer remains counted.
ENTRY_PEERS = _entry_peers(os.getenv("MAIMI_ENTRY_PEERS", ""))


def _start_addresses(request: Request) -> tuple[str, str | None]:
    """Always retain the peer bucket. Verified headers can only add a limit."""
    if not request.client:
        return "unknown", None
    try:
        peer = _address(request.client.host)
    except ValueError:
        return "unknown", None
    # Both entry points overwrite both headers with their observed source.
    # Do not infer a chain or read a forwarded ASGI peer a second time.
    if peer not in ENTRY_PEERS or not request.client.port:
        return peer, None
    try:
        real = request.headers.getlist("x-real-ip")
        forwarded = request.headers.getlist("x-forwarded-for")
        if len(real) != 1 or len(forwarded) != 1:
            return peer, None
        address = _address(real[0])
        if address == _address(forwarded[0]) and address not in ENTRY_PEERS:
            return peer, address
    except ValueError:
        pass
    return peer, None


class RedisDesktopStore:
    # Bound the 5-minute start records across gateway replicas. The peer here
    # is the transport peer supplied by ASGI, never a client-supplied header.
    # A whole office can share a reverse proxy. Allow one coordinated launch
    # wave under one peer, while keeping a distinct deployment-wide ceiling.
    START_LIMIT = 1200
    PEER_LIMIT = 720
    CLIENT_LIMIT = 600
    INSTANCE_LIMIT = 12
    FLOW_LIMIT = 4800
    # The shared application role supports expiring strings, not sorted sets.
    # Count live flows by expiration second (at most 300 entries). No instance,
    # verifier or flow ID is kept in this index. Expiry uses the Redis clock.
    ACTIVE = "megmeet:desktop:active-flow-counts:v2"

    # Call only after checking the exact stored flow. Prepare the serialized
    # counters before writing grants, then commit them with flow consumption.
    # Missing metadata on older pending records must never free another slot.
    RELEASE_SLOT = """local function release_slot(key,raw)
        local deadline=cjson.decode(raw).active_until
        if not deadline then return nil end
        local index=redis.call('GET',key)
        if not index then return nil end
        local slots=cjson.decode(index)
        local count=slots[deadline]
        if not count then return nil end
        if count>1 then slots[deadline]=count-1 else slots[deadline]=nil end
        return cjson.encode(slots)
    end
    """

    def __init__(self, redis):
        self.redis = redis

    def key(self, kind, token):
        return "megmeet:desktop:" + kind + ":" + _hash(token)

    async def create(self, flow, instance, challenge, ttl=300, remember_device=False, *, peer="unknown", client=None):
        if type(ttl) is not int or not 1 <= ttl <= 300:
            raise ValueError("Invalid desktop flow lifetime")
        record = {"instance": instance, "challenge": challenge, "status": "pending", "remember_device": remember_device}
        script = """local now=tonumber(redis.call('TIME')[1])
        local slots=cjson.decode(redis.call('GET',KEYS[4]) or '{}')
        local active=0
        local expires=now+tonumber(ARGV[2])
        local latest=expires
        for k,n in pairs(slots) do
          local until_sec=tonumber(k)
          if until_sec<=now then slots[k]=nil
          else active=active+n;latest=math.max(latest,until_sec) end
        end
        if active>=tonumber(ARGV[5]) then return -1 end
        if tonumber(redis.call('GET',KEYS[2]) or '0')>=tonumber(ARGV[3]) then return -1 end
        if tonumber(redis.call('GET',KEYS[3]) or '0')>=tonumber(ARGV[4]) then return -1 end
        if tonumber(redis.call('GET',KEYS[5]) or '0')>=tonumber(ARGV[6]) then return -1 end
        if KEYS[6] and tonumber(redis.call('GET',KEYS[6]) or '0')>=tonumber(ARGV[7]) then return -1 end
        local record=cjson.decode(ARGV[1])
        local deadline=tostring(expires)
        record.active_until=deadline
        slots[deadline]=(slots[deadline] or 0)+1
        local index=cjson.encode(slots)
        if not redis.call('SET',KEYS[1],cjson.encode(record),'EX',ARGV[2],'NX') then return 0 end
        if redis.call('INCR',KEYS[2])==1 then redis.call('EXPIRE',KEYS[2],60) end
        if redis.call('INCR',KEYS[3])==1 then redis.call('EXPIRE',KEYS[3],60) end
        if redis.call('INCR',KEYS[5])==1 then redis.call('EXPIRE',KEYS[5],60) end
        if KEYS[6] and redis.call('INCR',KEYS[6])==1 then redis.call('EXPIRE',KEYS[6],60) end
        redis.call('SET',KEYS[4],index,'EX',latest-now)
        return 1"""
        # Instance IDs are client-provided. They may only add a throttle, never
        # replace the shared transport, active-flow or global counters.
        keys = [self.key("flow", flow), "megmeet:desktop:start-count", self.key("start-peer", peer),
                self.ACTIVE, self.key("start-instance", instance)]
        if client:
            keys.append(self.key("start-client", client))
        result = await self.redis.eval(script, len(keys), *keys, json.dumps(record), ttl,
                                       self.START_LIMIT, self.PEER_LIMIT, self.FLOW_LIMIT,
                                       self.INSTANCE_LIMIT, self.CLIENT_LIMIT)
        if result == -1:
            raise iam.IAMFailure(429, "desktop_start_rate_limited")
        if result != 1:
            raise iam.IAMFailure(503, "desktop_store_unavailable")

    async def browser_claim(self, flow):
        script = """local raw=redis.call('GET',KEYS[1]); if not raw then return 0 end
        local d=cjson.decode(raw); if d.status~='pending' then return 0 end
        local ttl=redis.call('TTL',KEYS[1]); if ttl<=0 then return 0 end
        d.status='authorizing'; redis.call('SET',KEYS[1],cjson.encode(d),'EX',ttl); return cjson.encode(d)"""
        result = await self.redis.eval(script, 1, self.key('flow', flow))
        if not result:
            raise iam.IAMFailure(410, 'desktop_flow_unavailable')
        return json.loads(result)

    async def attach(self, state, flow):
        if not await self.redis.set(self.key("oauth", state), flow, ex=300, nx=True):
            raise iam.IAMFailure(503, "desktop_store_unavailable")

    async def pop_oauth(self, state):
        return await self.redis.getdel(self.key("oauth", state))

    async def complete(self, flow, sid, expires_at):
        script = """local raw=redis.call('GET',KEYS[1]); if not raw then return 0 end
        local d=cjson.decode(raw); if d.status~='authorizing' then return 0 end
        local ttl=redis.call('TTL',KEYS[1]); if ttl<=0 then return 0 end
        d.status='confirming';d.sid=ARGV[1];d.expires_at=tonumber(ARGV[2]);
        redis.call('SET',KEYS[1],cjson.encode(d),'EX',ttl);return 1"""
        if not await self.redis.eval(script, 1, self.key("flow", flow), sid, expires_at):
            raise iam.IAMFailure(410, "desktop_flow_unavailable")

    async def confirmation_create(self, confirmation, flow, binding):
        record = {"flow": flow, "binding": _hash(binding)}
        # Retain the one-time confirmation identifier on the original flow only.
        # A reopened page needs both that flow and the original HttpOnly cookie.
        script = """local raw=redis.call('GET',KEYS[1]); if not raw then return 0 end
        local d=cjson.decode(raw)
        if d.status~='confirming' or d.confirmation or redis.call('PTTL',KEYS[1])<=0 then return 0 end
        d.confirmation=ARGV[1]
        local updated=cjson.encode(d)
        if not redis.call('SET',KEYS[2],ARGV[2],'EX',300,'NX') then return 0 end
        redis.call('SET',KEYS[1],updated,'KEEPTTL');return 1"""
        if not await self.redis.eval(script, 2, self.key("flow", flow), self.key("confirmation", confirmation),
                                     confirmation, json.dumps(record)):
            raise iam.IAMFailure(410, "desktop_flow_unavailable")

    async def reopen(self, flow, binding):
        # Never recreate a consumed confirmation, extend its TTL or repeat OAuth.
        if not iam.OPAQUE.fullmatch(binding):
            return None
        raw = await self.redis.get(self.key("flow", flow))
        if not raw:
            return None
        record = json.loads(raw)
        confirmation = record.get("confirmation", "")
        if (record.get("status") != "confirming" or not iam.OPAQUE.fullmatch(confirmation)
                or record.get("expires_at", 0) <= time.time()):
            return None
        raw = await self.redis.get(self.key("confirmation", confirmation))
        if not raw:
            return None
        ticket = json.loads(raw)
        if ticket["flow"] != flow or not hmac.compare_digest(ticket["binding"], _hash(binding)):
            return None
        return confirmation

    async def confirm(self, confirmation, binding):
        key = self.key("confirmation", confirmation)
        raw = await self.redis.get(key)
        if raw is None:
            raise iam.IAMFailure(410, "desktop_confirmation_unavailable")
        record = json.loads(raw)
        if not hmac.compare_digest(record["binding"], _hash(binding)):
            raise iam.IAMFailure(403, "desktop_confirmation_denied")
        script = """if redis.call('GET',KEYS[1])~=ARGV[1] then return 0 end
        local raw=redis.call('GET',KEYS[2]);if not raw then return 0 end
        local d=cjson.decode(raw);if d.status~='confirming' then return 0 end
        local ttl=redis.call('TTL',KEYS[2]);if ttl<=0 then return 0 end
        d.status='ready';redis.call('SET',KEYS[2],cjson.encode(d),'EX',ttl)
        redis.call('DEL',KEYS[1]);return 1"""
        if not await self.redis.eval(script, 2, key, self.key("flow", record["flow"]), raw):
            raise iam.IAMFailure(410, "desktop_confirmation_unavailable")

    async def consume(self, flow, instance, challenge):
        # A wrong verifier or instance must neither reveal readiness nor consume
        # the legitimate desktop's flow. Compare constant-size SHA256 strings.
        raw = await self.redis.get(self.key("flow", flow))
        if raw is None:
            raise iam.IAMFailure(410, "desktop_flow_unavailable")
        record = json.loads(raw)
        if not (hmac.compare_digest(record["instance"], instance)
                and hmac.compare_digest(record["challenge"], challenge)):
            raise iam.IAMFailure(400, "desktop_invalid_proof")
        if record["status"] != "ready":
            return None
        script = self.RELEASE_SLOT + """if redis.call('GET',KEYS[1])~=ARGV[1] then return false end
        local index=release_slot(KEYS[2],ARGV[1])
        redis.call('DEL',KEYS[1])
        if index then redis.call('SET',KEYS[2],index,'KEEPTTL') end
        return ARGV[1]"""
        taken = await self.redis.eval(script, 2, self.key("flow", flow), self.ACTIVE, raw)
        if not taken:
            raise iam.IAMFailure(410, "desktop_flow_unavailable")
        return json.loads(taken)

    async def grant(self, token, sid, instance, ttl, challenge=None):
        record = {"sid": sid, "instance": instance, "expires_at": int(time.time()) + ttl,
                  "renewal_challenge": challenge}
        if not await self.redis.set(self.key("grant", token), json.dumps(record), ex=ttl, nx=True):
            raise iam.IAMFailure(503, "desktop_store_unavailable")

    async def read_grant(self, token):
        raw = await self.redis.get(self.key("grant", token))
        return json.loads(raw) if raw else None

    async def delete_grant(self, token):
        raw = await self.redis.getdel(self.key("grant", token))
        return json.loads(raw) if raw else None

    async def renew_grant(self, token, record, expires_at):
        # Compare the actual persisted grant, require a live underlying login
        # session, and never resurrect a concurrently logged-out credential.
        script = """local raw=redis.call('GET',KEYS[1]);if not raw then return 0 end
        local d=cjson.decode(raw);local expected=cjson.decode(ARGV[1])
        local now=tonumber(redis.call('TIME')[1])
        if d.sid~=expected.sid or d.instance~=expected.instance or
          d.renewal_challenge~=expected.renewal_challenge or d.expires_at<=now or
          not redis.call('GET',KEYS[2]) then return 0 end
        local remaining=redis.call('TTL',KEYS[2]);local session=cjson.decode(redis.call('GET',KEYS[2]))
        local persistent=session.version==4 and session.expires_at==0 and session.login_policy=='device-r40'
        if remaining==-1 and not persistent then return 0 end
        local expires=persistent and remaining==-1 and tonumber(ARGV[2]) or math.min(tonumber(ARGV[2]),now+remaining)
        if expires<=now then return 0 end
        d.expires_at=math.max(d.expires_at,expires)
        redis.call('SET',KEYS[1],cjson.encode(d),'EX',d.expires_at-now)
        return d.expires_at"""
        result = await self.redis.eval(script, 2, self.key('grant', token),
            'megmeet:iam:session:' + iam._digest(record['sid']), json.dumps(record), expires_at)
        if not result:
            raise iam.IAMFailure(401, 'desktop_session_expired')
        return int(result)


def desktop_store(service):
    injected = getattr(service, "desktop_store", None)
    if injected is not None:
        return injected
    redis = getattr(service.store, "redis", None)
    return RedisDesktopStore(redis) if redis is not None else None


def _actor(user, sid):
    return TrustedActor(user["user_no"], user["account_no"], user.get("display_name", ""),
                        tuple(user["organization_codes"]), sid)


async def complete_desktop_callback(service, state, sid, ttl, user):
    store = desktop_store(service)
    if store is None:
        return None  # Existing cookie-service unit fixtures have no Redis.
    flow = await store.pop_oauth(state)
    if flow is None:
        return None
    try:
        # Keep the absolute provider-bounded IAM session. The desktop receives
        # only a short grant and must prove possession to renew within it.
        await store.complete(flow, sid, int(time.time()) + ttl)
        confirmation, binding = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        await store.confirmation_create(confirmation, flow, binding)
    except Exception:
        await service.store.session_delete(sid)
        raise
    response = desktop_signin_page(confirmation, verification_code(flow))
    response.set_cookie(CONFIRM_COOKIE, binding, max_age=300, path=PREFIX,
                        httponly=True, secure=service.config.secure_cookie, samesite="strict")
    response.delete_cookie(iam.BINDING_COOKIE, path="/v1/iam", secure=service.config.secure_cookie,
                           httponly=True, samesite="lax")
    return response


async def validate_trusted_actor(actor: TrustedActor) -> TrustedActor:
    if not isinstance(actor, TrustedActor):
        raise iam.IAMFailure(401, "trusted_actor_required")
    async def run(service):
        current = await service.authenticate(actor.auth_session_id)
        if current is None or current["user_no"] != actor.user_no or current["account_no"] != actor.account_no:
            raise iam.IAMFailure(401, "desktop_session_expired")
        from dataclasses import replace
        return replace(_actor(current, actor.auth_session_id),network_mode=actor.network_mode,
                       task_network_mode=actor.task_network_mode,task_session_id=actor.task_session_id)
    return await iam._with_service(run)


async def authenticate_desktop_request(request: Request) -> TrustedActor | None:
    authorization = request.headers.get("authorization", "")
    if not authorization.startswith("Bearer "):
        return None
    token = authorization[7:]
    if not TOKEN.fullmatch(token):
        raise iam.IAMFailure(401, "desktop_session_invalid")
    async def run(service):
        store = desktop_store(service)
        record = await store.read_grant(token)
        if record is None or record.get("expires_at", 0) <= time.time():
            raise iam.IAMFailure(401, "desktop_session_expired")
        user = await service.authenticate(record["sid"])
        if user is None:
            raise iam.IAMFailure(401, "desktop_session_expired")
        request.state.desktop_instance_id = record["instance"]
        return _actor(user, record["sid"])
    return await iam._with_service(run)


async def require_trusted_actor(request: Request) -> TrustedActor:
    if os.getenv("AUTH_MODE", "iam_direct").lower() != "iam_direct":
        raise iam.IAMFailure(503, "iam_direct_required")
    cached = getattr(request.state, "trusted_actor", None)
    if isinstance(cached, TrustedActor):
        return cached
    if request.headers.get("authorization"):
        actor = await authenticate_desktop_request(request)
        if actor is None:
            raise iam.IAMFailure(401, "desktop_session_invalid")
        return actor
    user = await iam.authenticate_request(request)
    if user is None:
        raise iam.IAMFailure(401, "authentication_required")
    return _actor(user, request.cookies.get(iam.SESSION_COOKIE, ""))


class StartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instance_id: str = Field(max_length=36)
    code_challenge: str = Field(min_length=43, max_length=43)
    remember_device: StrictBool = False


class ExchangeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    flow_id: str = Field(min_length=40, max_length=128)
    instance_id: str = Field(max_length=36)
    code_verifier: str = Field(min_length=43, max_length=128)


    device_id: str | None = Field(default=None, max_length=36)
    resume_token: str | None = Field(default=None, max_length=47)
    request_id: str | None = Field(default=None, max_length=36)


class RenewBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    instance_id: str = Field(max_length=36)
    code_verifier: str = Field(min_length=43, max_length=128)


router = APIRouter(prefix=PREFIX)


def _check_mode(request):
    iam._enabled()
    # Native main-process requests have no Origin; reject cross-site web starts.
    origin = request.headers.get("origin")
    if origin and origin != iam.IAMConfig.from_env().public_origin:
        raise iam.IAMFailure(403, "desktop_origin_denied")


@router.post("/start")
async def start(request: Request, body: StartBody):
    _check_mode(request)
    _instance(body.instance_id)
    if not CHALLENGE.fullmatch(body.code_challenge):
        raise iam.IAMFailure(400, "desktop_invalid_proof")
    async def run(service):
        flow = secrets.token_urlsafe(32)
        store = desktop_store(service)
        options = {}
        if isinstance(store, RedisDesktopStore):
            options["peer"], options["client"] = _start_addresses(request)
        if body.remember_device:
            if service.config.identity_mode != 'sso_tokenkey':
                raise iam.IAMFailure(503, 'desktop_remembered_login_unavailable')
            options["remember_device"] = True
        await store.create(flow, body.instance_id, body.code_challenge, **options)
        return JSONResponse({"remembered_login": service.config.identity_mode == 'sso_tokenkey',
                             "remembered_login_protocol": 1, "browser_reopen": isinstance(store, RedisDesktopStore),
                             "flow_id": flow, "expires_in": 300, "verification_code": verification_code(flow),
                             "browser_url": service.config.public_origin + PREFIX + "/authorize?" + urlencode({"flow": flow})},
                            headers=HEADERS)
    return await iam._with_service(run)


@router.get("/authorize")
async def authorize(request: Request, flow: str = ""):
    _check_mode(request)
    if not iam.OPAQUE.fullmatch(flow):
        raise iam.IAMFailure(400, "desktop_flow_invalid")
    async def run(service):
        store = desktop_store(service)
        try:
            claimed = await store.browser_claim(flow)
        except iam.IAMFailure as exc:
            if exc.status != 410 or not isinstance(store, RedisDesktopStore):
                raise
            confirmation = await store.reopen(flow, request.cookies.get(CONFIRM_COOKIE, ""))
            if not confirmation:
                raise
            return desktop_signin_page(confirmation, verification_code(flow))
        if isinstance(claimed, dict) and claimed.get('remember_device') is True:
            location, binding = await service.begin(policy='device-r40')
        else:
            location, binding = await service.begin()
        from urllib.parse import parse_qs, urlsplit
        state = parse_qs(urlsplit(location).query)["state"][0]
        await store.attach(state, flow)
        response = RedirectResponse(location, status_code=303, headers=HEADERS)
        response.set_cookie(iam.BINDING_COOKIE, binding, max_age=service.config.state_ttl,
                            httponly=True, secure=service.config.secure_cookie, samesite="lax", path="/v1/iam")
        return response
    return await iam._with_service(run)


@router.post("/confirm")
async def confirm(request: Request):
    _check_mode(request)
    config = iam.IAMConfig.from_env()
    if request.headers.get("origin") != config.public_origin:
        raise iam.IAMFailure(403, "desktop_confirmation_denied")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 512:
            raise iam.IAMFailure(400, "desktop_confirmation_invalid")
    try:
        values = parse_qs(raw.decode("ascii"), strict_parsing=True)
        if set(values) != {"confirmation"} or len(values["confirmation"]) != 1:
            raise ValueError()
        confirmation = values["confirmation"][0]
        binding = request.cookies.get(CONFIRM_COOKIE, "")
        if not iam.OPAQUE.fullmatch(confirmation) or not iam.OPAQUE.fullmatch(binding):
            raise ValueError()
    except (UnicodeError, ValueError, KeyError):
        raise iam.IAMFailure(400, "desktop_confirmation_invalid") from None
    async def run(service):
        await desktop_store(service).confirm(confirmation, binding)
        response = desktop_signin_page()
        response.delete_cookie(CONFIRM_COOKIE, path=PREFIX, secure=service.config.secure_cookie,
                               httponly=True, samesite="strict")
        return response
    return await iam._with_service(run)


@router.post("/exchange")
async def exchange(request: Request):
    _check_mode(request)
    from .desktop_device_auth import action_payload, action_body
    body = action_body(await action_payload(request), None, ExchangeBody)
    _instance(body.instance_id)
    if not iam.OPAQUE.fullmatch(body.flow_id):
        raise iam.IAMFailure(400, "desktop_flow_invalid")
    challenge = proof_challenge(body.code_verifier)
    async def run(service):
        store = desktop_store(service)
        if any(value is not None for value in (body.device_id, body.resume_token, body.request_id)):
            from .desktop_device_auth import exchange_remembered
            return await exchange_remembered(service, body, challenge)
        record = await store.consume(body.flow_id, body.instance_id, challenge)
        if record is not None and record.get('remember_device') is True:
            await service.store.session_delete(record['sid'])
            raise iam.IAMFailure(400, 'desktop_device_exchange_required')
        if record is None:
            return JSONResponse({"status": "pending"}, status_code=202, headers=HEADERS)
        user = await service.authenticate(record["sid"])
        ttl = min(_lifetime(), int(record["expires_at"] - time.time()))
        if user is None or ttl < 1:
            raise iam.IAMFailure(401, "desktop_session_expired")
        token = "mdt_" + secrets.token_urlsafe(32)
        await store.grant(token, record["sid"], body.instance_id, ttl, challenge)
        return JSONResponse({"access_token": token, "token_type": "Bearer", "expires_in": ttl, "renewal_supported": True,
                             "user": _actor(user, record["sid"]).public()}, headers=HEADERS)
    return await iam._with_service(run)


@router.post('/renew')
async def renew(request: Request):
    _check_mode(request)
    from . import desktop_device_auth as device
    payload = await device.action_payload(request)
    if 'kind' in payload:
        body = device.action_body(payload, 'device_resume', device.ResumeBody)
        return await device.resume(request, body)
    body = device.action_body(payload, None, RenewBody)
    _instance(body.instance_id)
    challenge = proof_challenge(body.code_verifier)
    authorization = request.headers.get('authorization', '')
    token = authorization[7:] if authorization.startswith('Bearer ') else ''
    if not TOKEN.fullmatch(token):
        raise iam.IAMFailure(401, 'desktop_session_invalid')
    async def run(service):
        store = desktop_store(service)
        record = await store.read_grant(token)
        if not record or record.get('expires_at', 0) <= time.time():
            raise iam.IAMFailure(401, 'desktop_session_expired')
        if (record.get('instance') != body.instance_id or
                not isinstance(record.get('renewal_challenge'), str) or
                not hmac.compare_digest(record['renewal_challenge'], challenge)):
            raise iam.IAMFailure(403, 'desktop_renewal_proof_denied')
        user = await service.authenticate(record['sid'])
        if user is None:
            raise iam.IAMFailure(401, 'desktop_session_expired')
        session_deadline = await service.session_deadline(record['sid'], user['user_no'], user['account_no'])
        deadline = min(int(time.time()) + _lifetime(), session_deadline)
        expires = await store.renew_grant(token, record, deadline)
        return JSONResponse({'expires_in': max(0, expires - int(time.time())),
            'user': _actor(user, record['sid']).public()}, headers=HEADERS)
    return await iam._with_service(run)


@router.get("/session")
async def session(request: Request):
    _check_mode(request)
    if 'capabilities' in request.query_params:
        if list(request.query_params.multi_items()) != [('capabilities', 'remembered-login-v1')]:
            raise iam.IAMFailure(400, 'desktop_request_invalid')
        from .desktop_device_auth import capabilities
        return await capabilities(request)
    actor = await authenticate_desktop_request(request)
    if actor is None:
        raise iam.IAMFailure(401, "desktop_session_invalid")
    return JSONResponse({"authenticated": True, "user": actor.public()}, headers=HEADERS)


@router.post("/logout")
async def logout(request: Request):
    _check_mode(request)
    from . import desktop_device_auth as device
    payload = await device.action_payload(request, allow_empty=True)
    if 'kind' in payload:
        body = device.action_body(payload, 'device_logout', device.DeviceLogoutBody)
        return await device.device_logout(request, body)
    if payload:
        raise iam.IAMFailure(400, 'desktop_request_invalid')
    authorization = request.headers.get("authorization", "")
    token = authorization[7:] if authorization.startswith("Bearer ") else ""
    if not TOKEN.fullmatch(token):
        raise iam.IAMFailure(401, "desktop_session_invalid")
    async def run(service):
        record = await desktop_store(service).delete_grant(token)
        if record is not None:
            await service.store.session_delete(record["sid"])
        return JSONResponse({"revoked": True}, headers=HEADERS)
    return await iam._with_service(run)
