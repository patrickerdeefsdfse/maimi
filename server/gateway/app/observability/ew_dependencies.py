"""Optional upstream HTTP checks. Run only from the gateway's monitoring path."""
import asyncio

import httpx

from ..ew_origin import origin_for


DEPENDENCIES = {
    "material-selection": ("ew-material", "物料选型接口"),
    "enterprise-knowledge": ("ew-kb", "企业知识库接口"),
}
STATES = {"not_configured": "未配置", "available": "健康接口可达", "unavailable": "健康接口异常"}


async def check(client, skill):
    try:
        origin = origin_for(skill)
        if not origin:
            return "not_configured"
        async with asyncio.timeout(2):
            async with client.stream("GET", origin + "/api/health") as response:
                return "available" if response.status_code == 200 else "unavailable"
    except (ValueError, httpx.HTTPError, TimeoutError):
        return "unavailable"


async def sample_dependencies():
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=1.8) as client:
        return dict(zip(DEPENDENCIES, await asyncio.gather(*(check(client, skill) for skill in DEPENDENCIES))))


def add_to_report(view, states):
    for skill, (scope, title) in DEPENDENCIES.items():
        state = states.get(skill, "unavailable")
        view["coverage"][title] = STATES[state]
        if state == "unavailable":
            view["alerts"].append({"code": "EW_HEALTH_UNAVAILABLE", "scope": scope, "severity": "warning"})
