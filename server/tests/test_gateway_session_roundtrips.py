"""Exercise the exact on-request auth path without real employee data or upstream traffic."""
import asyncio
import json
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet
from app import iam_oauth as iam, enterprise_connectors as connectors
from app import personal_cloud as cloud, personal_model_proxy as proxy


class Identity(IsolatedAsyncioTestCase):
    def setUp(self):
        self.sid = "a" * 48
        self.owner = "USER01"
        self.enterContext(patch.object(iam, "_token_cipher", return_value=Fernet(Fernet.generate_key())))
        self.store = SimpleNamespace(session_read=AsyncMock(), verified_personal_ttl=AsyncMock(return_value=42))
        self.iam = iam.IAMService(SimpleNamespace(identity_mode='sso_tokenkey'), self.store)
        self.store.session_read.return_value = self.issue("fixture-first")

    def issue(self, value):
        end = int(time.time()) + 7200
        key = proxy.PersonalCredential(self.owner, value, end)
        return dict(version=iam.PERSONAL_SESSION_VERSION, user_no=self.owner, account_no=self.owner,
                    expires_at=end, personal_credential_encrypted=iam._encrypt_personal_credential(
                        self.sid, self.owner, self.owner, key, end))

    async def resolve(self):
        return await self.iam.personal_model_credential(self.sid, self.owner, self.owner)

    async def test_one_read_one_final_verification_and_no_key_reuse(self):
        old = await self.resolve()
        self.store.session_read.assert_awaited_once_with(self.sid)
        self.store.verified_personal_ttl.assert_awaited_once_with(self.sid, self.store.session_read.return_value)
        self.assertLessEqual(old.expires_at, int(time.time()) + 42)
        self.store.session_read.return_value = self.issue("fixture-next")
        self.assertNotEqual(old.api_key, (await self.resolve()).api_key)
        self.store.session_read.return_value = None
        with self.assertRaises(iam.IAMFailure):
            await self.resolve()

    async def test_changed_epoch_timeout_and_cross_account(self):
        self.store.verified_personal_ttl.side_effect = iam.IAMFailure(401, "iam_session_revoked")
        with self.assertRaisesRegex(iam.IAMFailure, "iam_session_revoked"):
            await self.resolve()
        self.store.verified_personal_ttl.side_effect = None
        self.store.verified_personal_ttl.return_value = -2
        with self.assertRaises(iam.IAMFailure):
            await self.resolve()
        self.store.verified_personal_ttl.return_value = 10
        for args in [(self.sid,"USER02",self.owner), (self.sid,self.owner,"USER02"),
                     ("x"*48,self.owner,self.owner)]:
            with self.assertRaises(iam.IAMFailure):
                await self.iam.personal_model_credential(*args)

    async def test_recheck_after_promotion(self):
        new = self.issue("fixture-promoted")
        with patch.object(iam.persistent, "promote_session", AsyncMock(return_value=new)):
            self.assertEqual((await self.resolve()).api_key, "fixture-promoted")
            self.store.verified_personal_ttl.assert_awaited_once_with(self.sid, new)

    async def test_disabled_directory_cannot_issue_key(self):
        self.iam.config.identity_mode = "directory"
        with self.assertRaises(iam.IAMFailure):
            await self.resolve()
        self.store.session_read.assert_not_awaited()


class HotPaths(IsolatedAsyncioTestCase):
    async def test_quota_one_trip_per_call(self):
        store = connectors.RedisConnectorStore.__new__(connectors.RedisConnectorStore)
        store.redis = AsyncMock()
        store.redis.eval.side_effect = [(30,300),(31,0),(1,301)]
        await store.budget("fixture")
        for code in ("connector_rate_limit", "connector_global_rate_limit"):
            with self.assertRaisesRegex(connectors.ConnectorFailure, code):
                await store.budget("fixture")
        self.assertEqual(store.redis.eval.await_count, 3)
        args = store.redis.eval.await_args.args
        self.assertEqual(args[1],2)
        self.assertNotEqual(args[2],args[3])

    async def test_reject_invalid_open_before_database_writes(self):
        actor = SimpleNamespace(network_mode="public")
        with patch.object(cloud,"actor_for", AsyncMock(return_value=actor)), \
                patch.object(cloud,"ensure_personal_workspace") as ensure:
            for chunks in ((b'{"employee":"another"}',),(b'{' * 100,b'0' * 29),(b'[]',),(b'{"queue_request_id":"bad"}',)):
                async def stream():
                    for piece in chunks:
                        yield piece
                with self.assertRaises(iam.IAMFailure) as error:
                    await cloud.open_workspace(SimpleNamespace(stream=stream))
                self.assertEqual(error.exception.status,400)
            ensure.assert_not_called()
