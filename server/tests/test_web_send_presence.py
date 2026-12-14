"""Sending never skips authentication, host renewal or a failed host check."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from starlette.requests import Request
from app import personal_cloud as cloud


class SendPresence(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def request(*, probe=True, bearer=False, foreground=True):
        headers = [(b'x-maimi-presence', b'before-send')] if probe else []
        if bearer:
            headers.append((b'authorization', b'Bearer fixture'))
        data = json.dumps(dict(client_id=str(uuid4()), present=True, foreground=foreground)).encode()
        return Request(dict(type='http', headers=headers),
                       AsyncMock(return_value=dict(type='http.request', body=data)))

    async def test_only_foreground_cookie_send_skips_the_extra_activity_call(self):
        actor = SimpleNamespace(auth_session_id='fixture')
        for options, skip in [({}, True), ({'foreground':False}, False),
                              ({'bearer':True}, False), ({'probe':False}, False)]:
            with self.subTest(options=options), patch.object(cloud,'actor_for',AsyncMock(return_value=actor)) as auth, \
                 patch.object(cloud,'touch_host',AsyncMock()) as renew, patch.object(cloud,'owner_key',return_value='qa'), \
                 patch.object(cloud,'manager',AsyncMock(return_value={'busy':True})) as manager:
                result = await cloud.client_presence(self.request(**options))
                self.assertEqual(auth.await_count,2)
                renew.assert_awaited_once()
                self.assertIs(renew.await_args.kwargs['activity'],False)
                self.assertEqual(manager.await_count,0 if skip else 1)
                self.assertIs(json.loads(result.body)['busy'],None if skip else True)

    async def test_missing_workspace_is_not_reported_ready(self):
        with patch.object(cloud,'actor_for',AsyncMock(return_value=SimpleNamespace(auth_session_id='fixture'))), \
             patch.object(cloud,'touch_host',AsyncMock(side_effect=cloud.IAMFailure(409,'personal_cloud_open_required'))):
            with self.assertRaises(cloud.IAMFailure) as error:
                await cloud.client_presence(self.request())
            self.assertEqual(error.exception.status,409)
