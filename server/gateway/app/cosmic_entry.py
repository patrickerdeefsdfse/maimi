"""Serve the portal theme and optional deployment-supplied artwork."""
import json
import logging
import os
import re
from datetime import date
from hashlib import sha256
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response
from .method_routes import method_routes

router = APIRouter()
THEME = Path(__file__).with_name("portal_theme")
PREFIX = "/maimi/web/cosmos/"
# Keep the digest self-contained on the intranet. Optional replacement entries
# use the same five fields and never cause the gateway to fetch external URLs.
_DECISION = "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-decision-2/"
_FLASH = "https://api-docs.deepseek.com/zh-cn/updates/"
_BRIEFS = {
    "news1": ("Google", "2026-12-15", "一批合同里，哪些漏了签名？",
              "Google 演示了如何让 Gemini Decision 2 逐份检查 PDF 合同，找出缺少供应商签名的文件。这样的初筛可以把需要人工复核的几份材料先挑出来。",
              _DECISION),
    "news2": ("DeepSeek", "2026-12-14", "Flash 1214 更新，重点改进多步骤任务",
              "这次更新加强了模型连续操作电脑、根据屏幕反馈继续任务的能力。麦米中的模型由公司按账号提供，可在「我的模型」里查看自己能用的选项。",
              _FLASH),
    "news3": ("OpenAI × Mazda", "2026-12-09", "马自达如何用 AI 改进汽车吸能盒？",
              "工程师先给出设计约束和碰撞仿真规则。Astra 尝试了多种几何结构，根据每次仿真的变形情况调整下一版。团队据此比较不同方案的重量和吸能表现。",
              "https://openai.com/index/mazda-openai-automotive-design-astra/"),
    "model1": ("Google · 多模态评估", "2026-12-15", "Gemini Decision 2",
               "按给定标准对文字、图片、音频、视频和 PDF 作判断或评分。适合检查材料是否齐全，或把客服录音分到对应的业务类别。", _DECISION),
    "model2": ("DeepSeek · 多步骤任务", "2026-12-14", "DeepSeek V4.1 Flash 1214",
               "面向需要连续多步执行的任务，比如读取屏幕、操作应用，再根据结果调整下一步。实际可操作范围取决于客户端和你授予的权限。", _FLASH),
    "model3": ("OpenAI · 编程与研究", "2026-12-11", "GPT-6.3 Astra",
               "适合编程、分析和研究。例如，给出已有代码、约束和测试目标，让模型比较几种修改方案，再由开发人员核验。",
               "https://help.openai.com/en/articles/9624314-model-release-notes"),
    "model4": ("Google · 实时语音与视频", "2026-12-02", "Gemini 4 Live",
               "可结合实时画面与语音进行交流，例如边展示设备边提问。同批发布的 Live Translate 面向实时语音翻译。",
               "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-4-live-gemini-4-live-translate/"),
}
_FIELDS = ("label", "date", "title", "summary", "source")
_HOSTS = frozenset(urlsplit(row[-1]).netloc for row in _BRIEFS.values())


def render_briefs(template, config=""):
    rows = dict(_BRIEFS)
    if config:
        try:
            if len(config) > 16384:
                raise ValueError
            entries = json.loads(config)
            if not isinstance(entries, dict) or not entries.keys() <= rows.keys():
                raise ValueError
            for key, fields in entries.items():
                if not isinstance(fields, dict) or fields.keys() != set(_FIELDS):
                    raise ValueError
                row = tuple(fields[field] for field in _FIELDS)
                for value, limit in zip(row, (36, 10, 64, 280, 400)):
                    if (not isinstance(value, str) or not value.strip() or len(value) > limit
                            or not value.isprintable() or "{" in value or "}" in value):
                        raise ValueError
                if date.fromisoformat(row[1]).isoformat() != row[1]:
                    raise ValueError
                link = urlsplit(row[-1])
                if (link.scheme != "https" or link.netloc not in _HOSTS or link.query or link.fragment
                        or not re.fullmatch(r"/[A-Za-z0-9_./-]*", link.path) or ".." in link.path):
                    raise ValueError
                rows[key] = row
        except (ValueError, RecursionError):
            logging.getLogger(__name__).warning("Invalid portal briefs, using packaged edition")
            rows = _BRIEFS
    for key, row in rows.items():
        for field, value in zip(_FIELDS, row):
            template = template.replace("{{" + key + "." + field + "}}", escape(value))
        template = template.replace("{{" + key + ".stamp}}", row[1].replace("-", "."))
    return template


LANDING_HTML = render_briefs((THEME / "landing_html.html").read_text(encoding="utf-8"),
                             os.environ.get("MAIMI_PORTAL_BRIEFS", ""))
WAITING_HTML = (THEME / "waiting_html.html").read_text(encoding="utf-8")
PROGRAMS = {
    "706865ac8e46fffe.css": "text/css",
    "706865ac8e46fffe.js": "text/javascript",
    "df995358f7975ea84a3b.css": "text/css",
    "135c51a9bb2b6b3db615.js": "text/javascript",
}
ARTWORK = {
    "17c9ab51caed8424dbae-nebula.png": ("background.png", "background.png", "image/png"),
    "nebula-nov5.png": ("background-alt.png", "background.png", "image/png"),
    "17432e1a34777091a186-maimi.png": ("logo.png", "logo.png", "image/png"),
    "8b6e086edfbca846bb00-maimi-nebula.jpg": ("wallpaper.jpg", "background.jpg", "image/jpeg"),
}


def artwork(name, override, fallback, mime):
    directory = os.environ.get("MAIMI_PORTAL_ASSETS")
    if directory:
        for approved_name in (override, name):
            path = Path(directory) / approved_name
            if path.is_file() and 0 < path.stat().st_size <= 16 * 1024 * 1024:
                data = path.read_bytes()
                signature = bytes.fromhex("89504e470d0a1a0a" if mime == "image/png" else "ffd8ff")
                if data.startswith(signature):
                    return data
    return (THEME / fallback).read_bytes()


ASSETS = {PREFIX + name: ((THEME / name).read_bytes(), mime) for name, mime in PROGRAMS.items()}
ASSETS.update({PREFIX + name: (artwork(name, *settings), settings[2]) for name, settings in ARTWORK.items()})


def _theme_asset(filename, content_type):
    # Only exact digest URLs are public. File names never come from requests.
    payload = (THEME / filename).read_bytes()
    public_url = PREFIX + sha256(payload).hexdigest()[:20] + "-" + filename
    ASSETS[public_url] = (payload, content_type)
    return public_url


HOME_URLS = {}
for filename, content_type in {
    "home.js": "text/javascript", "home.css": "text/css",
    "home-brand.svg": "image/svg+xml", "home-orbit.mp4": "video/mp4",
    "home-voyage.png": "image/png", "voyage-ship.webp": "image/webp",
    "maimi-icon.png": "image/png",
    "home-1.webp": "image/webp", "home-2.webp": "image/webp", "home-3.webp": "image/webp",
}.items():
    HOME_URLS[filename] = _theme_asset(filename, content_type)
    LANDING_HTML = LANDING_HTML.replace("{{" + filename + "}}", HOME_URLS[filename])

# The portal may hint only the fixed, content-addressed waiting-page files.
WAITING_URLS = {
    "home-brand.svg": HOME_URLS["home-brand.svg"],
    "maimi-icon.png": HOME_URLS["maimi-icon.png"],
    "waiting.css": _theme_asset("waiting.css", "text/css"),
    "waiting.js": _theme_asset("waiting.js", "text/javascript"),
}
for filename, public_url in WAITING_URLS.items():
    WAITING_HTML = WAITING_HTML.replace("{{" + filename + "}}", public_url)

# Already open portal, department and waiting pages can request their original CSS/JS
# from either gateway. Never substitute new content under an old digest.
for _name, _source in json.loads((THEME / 'portal_201.json').read_bytes()).items():
    _data = _source.encode('utf8')
    _path = PREFIX + sha256(_data).hexdigest()[:20] + '-' + _name
    ASSETS[_path] = (_data, 'text/css' if _name.endswith('.css') else 'text/javascript')

from .ai_platform import register as register_ai_platform
from .ai_hr import router as hr_router

AI_URLS = register_ai_platform(router, ASSETS, THEME, HOME_URLS, PREFIX)
router.include_router(hr_router)

PUBLIC_PATHS = frozenset(ASSETS)
ETAGS = {url: '"' + sha256(body).hexdigest() + '"' for url, (body, _) in ASSETS.items()}


@method_routes(router, "/maimi/web/cosmos/{name}", methods=["GET", "HEAD"])
async def cosmic_asset(request: Request, name: str):
    url = request.url.path
    item = ASSETS.get(url)
    if item is None or request.url.query:
        return Response(status_code=404, headers={"Cache-Control": "no-store"})
    body, mime = item
    headers = {
        "Cache-Control": "public, no-cache" if name in ARTWORK else "public, max-age=31536000, immutable",
        "ETag": ETAGS[url],
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    validators = {value.strip().removeprefix("W/") for value in request.headers.get("if-none-match", "").split(",")}
    if "*" in validators or ETAGS[url] in validators:
        return Response(status_code=304, headers=headers)
    if mime == "video/mp4":
        # Stream ranges for seeking and for Safari's initial two-byte check.
        return FileResponse(THEME / "home-orbit.mp4", media_type=mime, headers=headers)
    if mime == "image/svg+xml":
        headers["Content-Security-Policy"] = "default-src 'none'; img-src data:; sandbox"
    headers["Content-Length"] = str(len(body))
    return Response(body if request.method == "GET" else b"", media_type=mime, headers=headers)
