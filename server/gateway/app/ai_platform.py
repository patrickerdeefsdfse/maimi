"""Public application directory. Protected applications own their own routes."""
import asyncio
from hashlib import sha256
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse


# Catalog identifiers are also used by IAM and MCP. Only explicitly registered
# static shells can become public. Each API retains its own permission checks.
CATALOG = {
    "hr": (),  # HR is rendered by the protected report handler.
    "materials": ("materials.css", "materials.js"),
    "ce": ("ce.css", "ce.js"),
    "heatsink": ("heatsink.css", "heatsink.js"),
}


def render_directory(template, returns):
    for key in CATALOG:
        token = "{{entry." + key + "}}"
        target = "/maimi/ai/" + key + "/"
        if template.count(token) != 1 or target not in returns:
            raise ValueError("missing or duplicate application entry: " + key)
        template = template.replace(token, target)
    if "{{" in template:
        raise ValueError("unresolved directory asset")
    return template


def register(router: APIRouter, assets: dict, theme: Path, home_urls: dict, prefix: str) -> dict:
    path = "/maimi/ai/"
    urls = {name: home_urls[name] for name in ("maimi-icon.png", "home-brand.svg")}
    for name, mime in (("ai.css", "text/css"), ("ai.js", "text/javascript")):
        data = (theme / name).read_bytes()
        url = prefix + sha256(data).hexdigest()[:20] + "-" + name
        assets[url] = (data, mime)
        urls[name] = url

    from .materials import router as department_api
    from .ce_board import router as ce_api
    from .ce_intake import router as ce_intake_api
    from .heatsink_board import router as heatsink_api
    from . import hr_refresh, iam_oauth
    from .hr_permissions import router as permissions_router
    from . import hr_permissions, performance
    department = urls.copy()
    files = (name for group in CATALOG.values() for name in group)
    for filename in ("departments.css", *files):
        data = (theme / filename).read_bytes()
        url = prefix + sha256(data).hexdigest()[:20] + "-" + filename
        assets[url] = (data, "text/css" if filename.endswith(".css") else "text/javascript")
        department[filename] = url
    template = (theme / "ai.html").read_text(encoding="utf-8")
    if "{{departments.css}}" in template:
        urls["departments.css"] = department["departments.css"]
    for name, url in urls.items():
        template = template.replace("{{" + name + "}}", url)
    body = render_directory(template, iam_oauth.FIXED_RETURNS).encode("utf-8")
    # The authentication middleware derives exact public paths from this map.
    # Only the directory itself and its immutable frontend programs are public.
    assets[path] = (body, "text/html")
    headers = {
        "Cache-Control": "no-store",
        "Content-Length": str(len(body)),
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": (
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "connect-src 'none'; worker-src 'none'; frame-src 'none'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'none'"
        ),
    }

    @router.api_route(path, methods=["GET", "HEAD"], include_in_schema=False)
    async def ai_directory(request: Request):
        entries = []
        if request.cookies.get(iam_oauth.SESSION_COOKIE):
            # The public catalog does not pass through protected-route middleware.
            # Share only this request's IAM result. Each app checks access again.
            try:
                request.state.hr_portal_actor = await iam_oauth.authenticate_request(request)
            except Exception:
                request.state.hr_portal_actor = None
            if request.state.hr_portal_actor:
                upload, permissions = await asyncio.gather(
                    hr_refresh.show_link(request), hr_permissions.show_link(request), return_exceptions=True)
                if upload is True:
                    entries.append((hr_refresh.PREFIX, "更新人力数据"))
                if permissions is True:
                    entries.append(("/maimi/ai/hr/permissions/", "HR 权限管理"))
        if entries:
            anchor = b'<p class="access">'
            links = " ".join(f'<a class="primary" href="{url}">{label}</a>' for url, label in entries)
            personal = body.replace(anchor, b" " + links.encode() + anchor, 1)
            return HTMLResponse(personal if request.method == "GET" else b"", headers={
                **headers, "Cache-Control": "private, no-store", "Vary": "Cookie",
                "Content-Length": str(len(personal)),
            })
        return HTMLResponse(body if request.method == "GET" else b"", headers=headers)

    def page(space):
        route = path + space + "/"
        html = (theme / (space + ".html")).read_text(encoding="utf-8")
        for filename, url in department.items():
            html = html.replace("{{" + filename + "}}", url)
        if "{{" in html:
            raise ValueError("unresolved department asset")
        content = html.encode("utf-8")
        assets[route] = (content, "text/html")
        protection = headers["Content-Security-Policy"].replace("connect-src 'none'", "connect-src 'self'")
        meta = {**headers, "Content-Security-Policy": protection, "Content-Length": str(len(content))}

        @router.api_route(route, methods=["GET", "HEAD"], include_in_schema=False, name="ai_" + space)
        async def shell(request: Request):
            return HTMLResponse(content if request.method == "GET" else b"", headers=meta)

    for key, scripts in CATALOG.items():
        if scripts:
            page(key)
    router.include_router(department_api)
    router.include_router(ce_api)
    router.include_router(ce_intake_api)
    router.include_router(heatsink_api)
    router.include_router(hr_refresh.router)
    router.include_router(permissions_router)
    router.include_router(performance.router)
    return urls
