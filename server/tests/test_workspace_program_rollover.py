import gzip
import json
import os
import re
from unittest.mock import patch
import hashlib
import unittest

from starlette.requests import Request
from app import cosmic_entry, production_landing, personal_cloud_web as web


def request(path, headers=(), method="GET"):
    return Request({"type": "http", "method": method, "scheme": "https", "path": path,
                    "query_string": b"", "server": ("example.invalid", 443), "headers": list(headers)})


class WorkspaceProgramRollover(unittest.IsolatedAsyncioTestCase):

    def test_prior_deployed_urls_keep_exact_bytes_when_assets_are_bundled(self):
        theme = cosmic_entry.THEME
        originals = json.loads((theme / 'portal_201.json').read_bytes())
        self.assertEqual(set(originals), {'home.css', 'home.js', 'waiting.css', 'ce.js',
                                          'heatsink.css', 'heatsink.js', 'materials.js'})
        for name, source in originals.items():
            data = source.encode()
            url = cosmic_entry.PREFIX + hashlib.sha256(data).hexdigest()[:20] + '-' + name
            self.assertIn(url, web.PUBLIC_WEB_PATHS)
            self.assertEqual(cosmic_entry.ASSETS[url][0], data)
        aliases = {
            "sibling-departments.css": "departments.css",
            "sibling-home.css": "home.css", "sibling-home.js": "home.js",
            "adjacent.css": "home.css", "adjacent.js": "home.js",
            "transition.css": "home.css", "transition.js": "home.js",
            "rollover-home.css": "home.css", "rollover-home.js": "home.js",
        }
        for source, public in aliases.items():
            path = theme / source
            if not path.is_file():
                continue  # Production adds these immutable prior versions at packaging.
            data = path.read_bytes()
            url = cosmic_entry.PREFIX + hashlib.sha256(data).hexdigest()[:20] + "-" + public
            self.assertIn(url, web.PUBLIC_WEB_PATHS)
            self.assertEqual(cosmic_entry.ASSETS[url][0], data)
        if (theme.parent / "web_brand_images.py").is_file():
            from app.web_brand_images import HOME_ICON_URL
            self.assertIn(HOME_ICON_URL, web.PUBLIC_WEB_PATHS)
            self.assertEqual(web.HOME_ICON_URL, HOME_ICON_URL)

    async def test_previous_and_current_immutable_programs_have_their_advertised_bytes(self):
        urls = (web._PRIOR_WORKSPACE_URL, web._V1_WORKSPACE_URL, web._SITE_V1_URL, web.WORKSPACE_URL, *web._R4_REPRESENTATIONS)
        self.assertEqual(len(set(urls)), 15)
        self.assertIn(web._WORKSPACE_201_URL, urls)
        self.assertEqual(web._LEGACY_WORKSPACE_URL, '/maimi/web/static/8f87f70433fd3f94ebd5c64e5b6a68f6fedc8101933ab3063a04dedbfe2dd399-workspace.js')
        self.assertIn('/maimi/web/static/d9680dc94015a31af6ad550fbf9c86a2a877943b1b156cb4e934e40516020b37-workspace.js', urls)
        self.assertIn('/maimi/web/static/d0160901fe7234f55082416c1b1af678bf84a21b89744ff90af99328ffa97cc9-workspace.js', urls)
        self.assertIn(web._LEGACY_WORKSPACE_URL, urls)
        self.assertNotEqual(web._LEGACY_WORKSPACE_URL, web.WORKSPACE_URL)
        self.assertIn('/maimi/web/static/3c70724ee8b4a45007910e0df570e60d6e4a346192a77c8ae96aed317e0ccb98-workspace.js', urls)
        for url in urls:
            self.assertIn(url, web.PUBLIC_WEB_PATHS)
            for encoding in (b"identity", b"gzip"):
                with self.subTest(url=url, encoding=encoding):
                    response = await web.fixed_bridge(request(url, [(b"accept-encoding", encoding)]),
                                                      url.rsplit("/", 1)[1])
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("immutable", response.headers["cache-control"])
                    head = await web.fixed_bridge(request(url, [(b"accept-encoding", encoding)], method="HEAD"),
                                                  url.rsplit("/", 1)[1])
                    self.assertEqual(head.status_code, 200)
                    self.assertEqual(head.body, b"")
                    self.assertEqual(int(head.headers["content-length"]), len(response.body))
                    self.assertEqual(head.headers["etag"], response.headers["etag"])
                    raw = gzip.decompress(response.body) if encoding == b"gzip" else response.body
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), url.rsplit("/", 1)[1].split("-")[0])

    async def test_only_public_assets_are_speculative_and_save_data_is_respected(self):
        with patch.dict(os.environ, {"MAIMI_DEPLOYMENT_MODE": "production-ha"}):
            for save_data in (False, True):
                headers = [(b"save-data", b"on")] if save_data else []
                home = await production_landing.home(request("/maimi/", headers))
                waiting = await web.entry(request("/maimi/web/", headers + [(b"cookie", b"megmeet_iam_session=fixture")]))
                hinted = re.compile(r'<link rel="prefetch" [^>]*href="([^"]+)"')
                home_links = hinted.findall(home.body.decode())
                links = hinted.findall(waiting.body.decode())
                self.assertEqual(home_links, [] if save_data else [
                    web.ENTRY_PROGRAM_URL, cosmic_entry.WAITING_URLS['waiting.css'],
                    cosmic_entry.WAITING_URLS['waiting.js']])
                self.assertEqual(b'rel="preload" as="image"' in home.body, not save_data)
                for url in home_links[1:]:
                    self.assertIn(url, web.PUBLIC_WEB_PATHS)
                    self.assertIn(url.encode(), waiting.body)
                if save_data:
                    self.assertEqual(links, [])
                else:
                    self.assertEqual(len(links), 2)
                    self.assertRegex(links[0], r"^/maimi/plugins/assets/entry\.css\?v=[0-9a-f]{24}$")
                    self.assertEqual(links[1], web.web_idle.PROGRAM_URL)
                for reply in (home, waiting):
                    self.assertIn("Save-Data", reply.headers["vary"])
                    self.assertEqual(reply.headers["cache-control"], "no-store")

    async def test_immutable_brand_and_fixed_html_preserve_bytes_and_head(self):
        async def brand(req):
            return await cosmic_entry.cosmic_asset(req, req.url.path.rsplit("/", 1)[-1])

        with patch.dict(os.environ, {"MAIMI_DEPLOYMENT_MODE": "production-ha"}):
            for path, render, extra in (
                ("/maimi/", production_landing.home, []),
                ("/maimi/web/", web.entry, []),
                ("/maimi/web/", web.entry, [(b"cookie", b"megmeet_iam_session=fixture")]),
                (cosmic_entry.HOME_URLS["home-brand.svg"], brand, []),
            ):
                raw = await render(request(path, extra))
                for hdr in ([(b"accept-encoding", b"gzip")],
                            [(b"accept-encoding", b"gzip, deflate, br")],
                            [(b"accept-encoding", b"gzip;q=0")],
                            [(b"accept-encoding", b"gzip"), (b"range", b"bytes=0-99")]):
                    body = await render(request(path, extra + hdr))
                    self.assertNotIn("content-encoding", body.headers)
                    self.assertEqual(body.body, raw.body)
                    self.assertEqual(raw.headers["content-security-policy"], body.headers["content-security-policy"])
                    head_render = web.entry_head if render is web.entry else render
                    head = await head_render(request(path, extra + hdr, "HEAD"))
                    self.assertEqual(head.body, b"")
                    self.assertNotIn("content-encoding", head.headers)
                    self.assertEqual(int(head.headers["content-length"]), len(body.body))

    async def test_rejected_gzip_does_not_get_recompressed_by_the_outer_middleware(self):
        from app.entry_compression import EntryCompression
        from starlette.responses import Response

        async def app(scope, receive, send):
            await Response(b"module" * 1000)(scope, receive, send)

        for quality, expected in ((b"gzip;q=0", False), (b"gzip", True)):
            messages = []

            async def send(message):
                messages.append(message)

            await EntryCompression(app)(
                request("/assets/module.js", [(b"accept-encoding", quality)]).scope, None, send)
            headers = dict(messages[0]["headers"])
            self.assertEqual(headers.get(b"content-encoding") == b"gzip", expected)

    async def test_signed_in_html_starts_admission_before_decorative_styles(self):
        response = await web.entry(request("/maimi/web/", [(b"cookie", b"megmeet_iam_session=fixture")]))
        body = response.body.decode()
        self.assertIn('fetchpriority="high" href="' + web.ENTRY_PROGRAM_URL + '"', body)
        self.assertIn('async fetchpriority="high" src="' + web.ENTRY_PROGRAM_URL + '"', body)
        self.assertIn(web.WORKSPACE_URL, body)
        self.assertIn("?.handoff();", web.WEB_SCRIPTS["entry_script"])
        self.assertTrue(web.BRIDGE_PROGRAMS["session"].startswith(web.LOAD_TIMING_SCRIPT + "\n"))


if __name__ == "__main__":
    unittest.main()
