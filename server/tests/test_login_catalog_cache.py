"""The model list must belong to a recent IAM exchange for this same account."""
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

from app import iam_oauth as iam, persistent_login as cache, personal_model_proxy as models


class RecentLoginCatalog(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.account = 'fixture'
        self.store = SimpleNamespace(redis=AsyncMock(), account_revocation_version=AsyncMock(return_value=0))
        self.service = iam.IAMService(None, self.store)
        self.recent = self.credential(models.DEFAULT_MODEL, 'deepseek-v4.1-flash-1214')
        self.enterContext(patch.object(iam, '_token_cipher', return_value=Fernet(Fernet.generate_key())))
        self.enterContext(patch.dict(os.environ, PERSONAL_KEY_ADAPTER='tokenkey',
                                     PERSONAL_KEY_TOKENKEY_URL='https://example.invalid/user-credentials'))
        self.fetch = self.enterContext(patch.object(models.TokenKeyProvider, 'resolve_access',
                                                    new=AsyncMock(return_value=self.recent)))

    def credential(self, *ids):
        return models.PersonalCredential(self.account, 'fixture', int(time.time()) + 100,
                                         tuple(models.PersonalModel(k, k) for k in ids))

    async def login(self):
        _, bound = await self.service.bind_sso_identity(self.account, 'fixture', int(time.time()) + 100)
        return models.preferred_flash(bound.models)

    async def test_legacy_miss_triggers_fresh_personal_grants(self):
        self.store.redis.eval.side_effect = [None, 1]
        self.assertEqual(await self.login(), 'deepseek-v4.1-flash-1214')
        self.fetch.assert_awaited_once()
        read, write = self.store.redis.eval.await_args_list
        self.assertIn('PTTL', read.args[0])
        self.assertIn("'EX'", write.args[0])
        self.assertEqual(write.args[-1], 60)
        self.assertNotIn('deepseek', write.args[4])

    async def test_fresh_grants_reused_without_extending_expiration(self):
        db = self.store.redis
        await cache.save_credential(self.store, self.account, self.recent, 0)
        encrypted = db.eval.await_args.args[4]
        db.reset_mock()
        db.eval.return_value = db.get.return_value = encrypted
        self.assertEqual(await self.login(), 'deepseek-v4.1-flash-1214')
        self.fetch.assert_not_awaited()
        db.eval.assert_awaited_once()
        self.assertNotIn('SET', db.eval.await_args.args[0])

    async def test_changed_epoch_and_new_catalog_without_1214(self):
        db = self.store.redis
        await cache.save_credential(self.store, self.account, self.recent, 0)
        db.eval.side_effect = [db.eval.await_args.args[4], 1]
        self.store.account_revocation_version.return_value = 1
        self.fetch.return_value = self.credential(models.DEFAULT_MODEL)
        self.assertEqual(await self.login(), models.DEFAULT_MODEL)
        self.fetch.assert_awaited_once()

    async def test_concurrent_revocation_never_saves(self):
        self.store.redis.eval.side_effect = [None, 0]
        with self.assertRaises(iam.IAMFailure) as failure:
            await self.login()
        self.assertEqual(failure.exception.status, 401)

    async def test_provider_error_does_not_restore_expired_grants(self):
        self.store.redis.eval.return_value = None
        self.fetch.side_effect = iam.IAMFailure(503, 'unavailable')
        with self.assertRaises(iam.IAMFailure) as failure:
            await self.login()
        self.assertEqual(failure.exception.status, 503)
        self.store.redis.eval.assert_awaited_once()
