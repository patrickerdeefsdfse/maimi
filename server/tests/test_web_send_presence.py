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
    def request(*, probe=True, bearer=False, foreground=True, measurements=()):
        headers = [(b'x-maimi-presence', b'before-send')] if probe else []
        headers.extend(measurements)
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

    async def test_periodic_web_probe_only_protects_a_manager_confirmed_busy_host(self):
        actor = SimpleNamespace(auth_session_id='fixture',user_no='QA')
        for foreground,bearer,busy,expected in [
            (True,False,True,1),(False,False,True,1),(False,False,False,0),
            (True,False,None,0),(True,False,False,0),(True,True,True,0),
        ]:
            req = self.request(probe=False,bearer=bearer,foreground=foreground,
                               measurements=[(b'x-maimi-presence',b'activity-status')])
            with self.subTest(foreground=foreground,bearer=bearer,busy=busy), \
                 patch.object(cloud,'actor_for',AsyncMock(return_value=actor)) as auth, \
                 patch.object(cloud,'touch_host',AsyncMock()) as renew, patch.object(cloud,'owner_key',return_value='qa'), \
                 patch.object(cloud,'manager',AsyncMock(return_value={'busy':busy})) as manager, \
                 patch.object(cloud.retention,'access') as retention:
                result = await cloud.client_presence(req)
                self.assertEqual(auth.await_count,2)
                renew.assert_awaited_once()
                self.assertIs(renew.await_args.kwargs['activity'],False)
                self.assertEqual(manager.await_count,1)
                self.assertEqual(retention.call_count,expected)
                if expected:retention.assert_called_once_with('qa','QA',activity=True)
                self.assertIs(json.loads(result.body)['busy'],busy)

    async def test_editor_measurements_are_exclusive_and_cookie_only(self):
        actor = SimpleNamespace(auth_session_id='fixture')
        chat = (b'x-maimi-chat-editor-ms', b'872')
        with patch.object(cloud,'actor_for',AsyncMock(return_value=actor)), \
             patch.object(cloud,'touch_host',AsyncMock()), patch('app.browser_timings.observe') as record:
            for options in ({'foreground':False}, {'bearer':True}):
                # Exercise the ordinary activity check even for excluded samples.
                with patch.object(cloud,'owner_key',return_value='qa'), patch.object(cloud,'manager',AsyncMock(return_value={})):
                    await cloud.client_presence(self.request(**options, measurements=[chat]))
            for extra in (chat, (b'x-maimi-editor-ms', b'4'), (b'x-maimi-workspace-editor-ms', b'2')):
                await cloud.client_presence(self.request(measurements=[chat, extra]))
            record.assert_not_called()
            for name in ('chat','reload','resume'):
                await cloud.client_presence(self.request(measurements=[(f'x-maimi-{name}-editor-ms'.encode(), b'872')]))
                record.assert_called_once_with('872', source=name)
                record.reset_mock()
            reply = (b'x-maimi-visible-reply-ms', b'1045')
            await cloud.client_presence(self.request(measurements=[reply, chat]))
            record.assert_not_called()
            await cloud.client_presence(self.request(measurements=[reply]))
            record.assert_called_once_with('1045', source='reply')
