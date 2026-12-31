"""Only the two fixed, signed-in HR performance entries may initiate navigation."""
from unittest import TestCase
from urllib.parse import quote

from starlette.requests import Request

from app import auth_middleware, cosmic_entry, iam_oauth, performance


class PerformanceGate(TestCase):
    def test_hr_directory_contains_both_boards_without_account_data(self):
        doc = cosmic_entry.ASSETS["/maimi/ai/"][0].decode()
        self.assertIn('href="/maimi/ai/hr/"', doc)
        self.assertIn('href="' + performance.PREFIX + '"', doc)
        self.assertNotIn("HRBP_SCOPES", doc)
        self.assertNotIn("INLINE_DATA", doc)
        self.assertNotIn(performance.ADMIN, doc)
        self.assertNotRegex(doc, r"M[0-9]{8}")

    def test_navigation_only(self):
        def check(path, query=b"", method="GET", accept=b"text/html"):
            req = Request(dict(type="http", scheme="https", method=method, path=path,
                               headers=[(b"accept", accept)], query_string=query, root_path=""))
            return auth_middleware.login_required(req, "sign in")
        for path in (performance.PREFIX, performance.ADMIN):
            self.assertIn(path, iam_oauth.FIXED_RETURNS)
            result = check(path)
            self.assertEqual(result.status_code, 303)
            self.assertEqual(result.headers["location"], "/v1/iam/login?return_to=" + quote(path, safe=""))
            self.assertEqual(check(path, b"scope=all").status_code, 401)
            self.assertEqual(check(path, method="POST").status_code, 401)
            self.assertEqual(check(path, accept=b"application/json").status_code, 401)
        self.assertEqual(check(performance.ADMIN + "status").status_code, 401)
        self.assertEqual(len(set(iam_oauth.FIXED_RETURNS.values())), len(iam_oauth.FIXED_RETURNS))
