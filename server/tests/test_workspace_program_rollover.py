import gzip
import hashlib
import unittest

from starlette.requests import Request
from app import personal_cloud_web as web


def request(path, headers=(), method="GET"):
    return Request({"type": "http", "method": method, "scheme": "https", "path": path,
                    "query_string": b"", "server": ("example.invalid", 443), "headers": list(headers)})


class WorkspaceProgramRollover(unittest.IsolatedAsyncioTestCase):
    async def test_previous_and_current_immutable_programs_have_their_advertised_bytes(self):
        urls = (web._PRIOR_WORKSPACE_URL, web._V1_WORKSPACE_URL, web._SITE_V1_URL, web.WORKSPACE_URL, *web._R4_REPRESENTATIONS)
        self.assertEqual(len(set(urls)), 13)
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
