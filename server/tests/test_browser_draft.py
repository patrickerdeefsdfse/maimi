"""The waiting page cannot read an account or authorize its own handoff."""
import base64
import json
import re
import unittest
from unittest.mock import AsyncMock, patch

from starlette.requests import Request

from app import personal_cloud_web as web


def request(sid='', marker=None, bearer=False):
    headers = []
    if sid:
        headers.append((b'cookie', b'megmeet_iam_session=' + sid.encode()))
    if marker is not None:
        headers.append((b'x-maimi-draft', marker.encode()))
    if bearer:
        headers.append((b'authorization', b'Bearer synthetic'))
    return Request({'type': 'http', 'method': 'GET', 'scheme': 'https',
                    'path': '/maimi/web/', 'query_string': b'', 'headers': headers})


class WaitingDraft(unittest.IsolatedAsyncioTestCase):
    def test_only_the_needed_half_is_served(self):
        entry = web.WEB_SCRIPTS['entry_script']
        chat = web.WORKSPACE_PROGRAM
        self.assertIn('function waiting()', entry)
        self.assertNotIn('function receive(id)', entry)
        self.assertIn('function receive(id)', chat)
        self.assertNotIn('function waiting()', chat)
        for script in (entry, chat):
            self.assertEqual(script.count('maimi.waiting-draft.v1'), 1)

    async def test_waiting_page_binds_without_fetching_identity(self):
        sid = 'A' * 43
        with patch.object(web.cloud, 'actor_for', AsyncMock()) as actor:
            anonymous = (await web.entry(request())).body
            self.assertNotIn(b'data-maimi-draft', anonymous)
            page = await web.entry(request(sid))
            actor.assert_not_awaited()
        self.assertIn('no-store', page.headers['cache-control'])
        self.assertNotIn(sid.encode(), page.body)
        tag = re.search(rb'data-maimi-draft="([a-f0-9]{88})"', page.body)[1].decode()
        self.assertEqual(tag, web._draft_binding(request(sid), tag[:24]))
        self.assertNotEqual(tag, web._draft_binding(request(sid)))
        self.assertEqual(web._draft_binding(request()), '')
        with patch.object(web, '_ACTIVE_WORKSPACE_URL', web._PRIOR_WORKSPACE_URL):
            self.assertEqual(web._draft_binding(request(sid)), '')

    async def test_same_login_distinct_pages_and_rotated_or_invalid_sessions(self):
        sid = 'A' * 43
        here = web._draft_binding(request(sid))
        there = web._draft_binding(request(sid))
        other = web._draft_binding(request('B' * 43))
        with patch.object(web.cloud, 'actor_for', AsyncMock()) as actor:
            async def fetch(sid, tag):
                response = await web.session(request(sid, tag))
                self.assertIn('no-store', response.headers['cache-control'])
                self.assertEqual(response.status_code, 200)
                body = json.loads(response.body)
                self.assertEqual(set(body), {'key'})
                self.assertEqual(len(base64.b64decode(body['key'])), 32)
                return body['key']

            first = await fetch(sid, here)
            self.assertEqual(first, await fetch(sid, there))
            self.assertNotEqual(first, await fetch('B' * 43, other))
            self.assertEqual(actor.await_count, 3)
            for req in (request(sid, other), request(sid, ''), request('', here),
                        request(sid, here, bearer=True), request(sid, 'z' * 88)):
                denied = await web.session(req)
                self.assertEqual(denied.status_code, 403)
                self.assertNotIn(first.encode(), denied.body)
        with patch.object(web.cloud, 'actor_for', AsyncMock(side_effect=web.iam.IAMFailure(401, 'expired'))):
            with self.assertRaises(web.iam.IAMFailure):
                await web.session(request(sid, here))
