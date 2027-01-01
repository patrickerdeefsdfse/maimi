"""Optional upstream HTTP checks. Run only from the gateway's monitoring path."""
import asyncio
import ssl

import httpx

from .. import ew_tokenkey
from ..ew_origin import origin_for
from ..ew_tls import certificate_failure, observe_login


LOGIN = "material-tokenkey"
DEPENDENCIES = {
    "material-selection": ("ew-material", "物料选型接口"),
    "enterprise-knowledge": ("ew-kb", "企业知识库接口"),
    LOGIN: ("ew-material-login", "物料登录入口（HTTPS）"),
}
STATES = {
    "not_configured": "未配置", "available": "健康接口可达", "unavailable": "健康接口异常",
    "expired": "TLS 证书已过期", "invalid": "TLS 证书校验失败",
}
LOGIN_ALERTS = {
    "expired": "EW_LOGIN_CERT_EXPIRED",
    "invalid": "EW_LOGIN_CERT_INVALID",
    "unavailable": "EW_LOGIN_HEALTH_UNAVAILABLE",
}


async def check(client, skill):
    try:
        if skill == LOGIN:
            if not ew_tokenkey.enabled(ew_tokenkey.MATERIAL):
                return "not_configured"
            origin = ew_tokenkey.origin()
        else:
            origin = origin_for(skill)
        if not origin:
            return "not_configured"
        async with asyncio.timeout(2):
            # Never reuse cookies from another probe or send an employee identity.
            request = httpx.Request("GET", origin + "/api/health")
            response = await client.send(request, stream=True, auth=None, follow_redirects=False)
            try:
                if skill == LOGIN and response.status_code == 200:
                    observe_login(origin, None)
                return "available" if response.status_code == 200 else "unavailable"
            finally:
                await response.aclose()
    except (httpx.HTTPError, ssl.SSLError) as exc:
        if skill == LOGIN:
            reason = certificate_failure(exc)
            if reason:
                observe_login(origin, reason)
            return reason or "unavailable"
        return "unavailable"
    except (ValueError, ew_tokenkey.EwFailure, TimeoutError):
        return "unavailable"


async def sample_dependencies():
    async with httpx.AsyncClient(verify=True, trust_env=False, follow_redirects=False, timeout=1.8) as client:
        # A failed upstream must not mask the state of a different entry.
        results = await asyncio.gather(*(check(client, skill) for skill in DEPENDENCIES), return_exceptions=True)
        return {skill: "unavailable" if isinstance(result, BaseException) else result
                for skill, result in zip(DEPENDENCIES, results)}


def add_to_report(view, states):
    for skill, (scope, title) in DEPENDENCIES.items():
        missing = skill == LOGIN and not ew_tokenkey.enabled(ew_tokenkey.MATERIAL)
        state = states.get(skill, "not_configured" if missing else "unavailable")
        view["coverage"][title] = STATES[state]
        if state in ("available", "not_configured"):
            continue
        code = LOGIN_ALERTS[state] if skill == LOGIN else "EW_HEALTH_UNAVAILABLE"
        view["alerts"].append({"code": code, "scope": scope, "severity": "warning"})
