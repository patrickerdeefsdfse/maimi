"""Offline checks for employee-scoped TokenKey calls to the approved EW material service."""
import json
import os
import ssl
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app import enterprise_connectors as api, ew_credentials, ew_readonly as ew, iam_oauth as iam
from app import ew_tls
from app.desktop_auth import TrustedActor
from app.personal_model_proxy import PersonalCredential


ORIGIN = "https://ew.example.org"
MANUAL_ORIGIN = "https://material.invalid"
IDENTITY = "/api/v1/auth/me"
METADATA = "/api/v1/search/metadata"
DATASHEETS = "/api/v1/search/datasheets"
TOKEN = "tk-" + "a1" * 32
MANUAL_KEY = "fixture-manual-material"


class EmployeeTokenKey(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(ew_tls, "_login_issue", None))
        self.enterContext(patch.dict(os.environ, {
            "IAM_IDENTITY_MODE": "sso_tokenkey",
            "PERSONAL_KEY_ADAPTER": "tokenkey",
            "MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN": ORIGIN,
            "MAIMI_EW_MATERIAL_ORIGIN": MANUAL_ORIGIN,
            "MAIMI_EW_KB_ORIGIN": "https://knowledge.invalid",
            "MAIMI_EW_TECHNICAL_CODES": "tech",
        }, clear=True))
        self.actor = TrustedActor("EMP001", "EMP001", "fixture", (), "fixture-session")
        self.current = self.actor
        self.grants = {ew.MATERIAL}
        for module in (api, ew_credentials):
            self.enterContext(patch.object(module, "granted_readonly_connectors",
                                           lambda owner: set(self.grants) if owner == self.actor.user_no else set()))
        self.bindings = {}
        store = AsyncMock()
        store.ew_binding.side_effect = lambda owner, source: self.bindings.get((owner, source))
        self.service = api.ConnectorService(store, Fernet(Fernet.generate_key()))

        self.credential = AsyncMock(return_value=PersonalCredential(self.actor.user_no, TOKEN, time.time() + 600))
        session = SimpleNamespace(config=SimpleNamespace(identity_mode="sso_tokenkey"),
                                  personal_model_credential=self.credential)

        async def with_service(callback):
            return await callback(session)

        self.enterContext(patch.object(iam, "_with_service", with_service))
        self.calls = []
        self.identity = {"username": self.actor.user_no, "email": "private-fixture@example.invalid"}
        self.result = {"categories": [{"name": "fixture-category"}]}
        self.overrides = {}
        self.after = {}
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.upstream), trust_env=False)
        self.addAsyncCleanup(client.aclose)
        self.enterContext(patch.object(ew, "_pool", return_value=client))
        # Also stop unintended calls via a separate client before any network I/O.
        self.enterContext(patch.object(httpx.AsyncHTTPTransport, "handle_async_request",
                                       side_effect=AssertionError("unexpected network transport")))

    def upstream(self, request):
        path = request.url.path
        self.calls.append((str(request.url), request.headers.get("x-api-key")))
        self.assertEqual(request.method, "POST" if path == DATASHEETS else "GET")
        self.assertNotIn("authorization", request.headers)
        self.assertNotIn("cookie", request.headers)
        self.assertNotIn(self.actor.auth_session_id, str(request.headers))
        self.assertNotIn(TOKEN, str(request.url))
        self.assertIn(path, (IDENTITY, METADATA, DATASHEETS))
        if path == DATASHEETS:
            self.assertEqual(json.loads(request.content), {"q": "fixture", "page": 1, "page_size": 10})
        if path in self.after:
            self.after[path]()
        if path in self.overrides:
            return self.overrides[path]
        data = self.identity if path == IDENTITY else self.result
        return httpx.Response(200, json={"code": 0, "data": data})

    def bind(self, source=ew.MATERIAL):
        owner = self.actor.user_no
        self.bindings[owner, source] = self.service.seal(
            owner, {"purpose": "ew-api-key", "connector": source, "key": MANUAL_KEY})

    def enable_managed_key(self):
        os.environ["MAIMI_EW_SERVICE_READ_SKILLS"] = ew.MATERIAL
        os.environ[ew.KEY_FILES[ew.MATERIAL]] = "/fixture/not-a-real-key-file"
        secret_path = self.enterContext(patch.object(ew, "Path"))
        secret_path.return_value.open.return_value.__enter__.return_value.read.return_value = b"fixture-service-key"
        return secret_path

    def invoke(self, skill=ew.MATERIAL, action="categories", **arguments):
        async def validate(actor):
            if actor != self.current:
                raise iam.IAMFailure(403, "connector_identity_changed")
            return self.current

        body = api.InvokeRequest(connector=skill, action=action, arguments=arguments, request_id=uuid4())
        return self.service.invoke(self.actor, body, actor_validator=validate)

    async def denied(self, *args):
        with self.assertRaises(api.ConnectorFailure) as caught:
            await self.invoke(*args)
        for private in (TOKEN, MANUAL_KEY, self.actor.auth_session_id, "private-fixture", "fixture-category"):
            self.assertNotIn(private, str(caught.exception))

    def assert_personal_calls(self, *paths):
        self.assertEqual(self.calls, [(ORIGIN + path, TOKEN) for path in paths])

    def certificate_error(self, code):
        cert = ssl.SSLCertVerificationError("private-fixture")
        cert.verify_code = code
        wrapped = OSError("opaque")
        wrapped.__context__ = cert
        error = httpx.ConnectError("opaque")
        error.__cause__ = wrapped
        raise error

    async def test_expired_login_certificate_stops_all_bom_actions_before_lookup(self):
        self.grants.add("bom-optimization")
        for action, args in (("categories", {}), ("search_materials", {"q": "fixture"}),
                             ("search_replacements", {"item_code": "TEST"}), ("search_datasheets", {"q": "fixture"})):
            with self.subTest(action=action), patch.dict(self.after, {IDENTITY: lambda: self.certificate_error(10)}):
                with self.assertRaises(api.HTTPException) as caught:
                    await api.respond(self.invoke("bom-optimization", action, **args))
                self.assertEqual(caught.exception.status_code, 502)
                self.assertEqual(caught.exception.headers, {"X-Maimi-EW-Error": "ew_material_tls_expired"})
                self.assertNotIn("private-fixture", caught.exception.detail)
                self.assertNotIn(TOKEN, caught.exception.detail)
        self.assert_personal_calls(*([IDENTITY] * 4))
        catalog = await self.service.catalog(self.actor)
        item = next(i for i in catalog["items"] if i["plugin_key"] == "bom-optimization")
        self.assertIn("证书已过期", item["reason"])
        self.assertTrue(all(not t["available"] for t in item["tools"]))
        self.assertIsNone(ew_tls.recent_login_issue(MANUAL_ORIGIN))
        # A successful revalidation restores availability immediately.
        self.assertEqual((await self.invoke())["status"], "completed")
        self.assertIsNone(ew_tls.recent_login_issue(ORIGIN))

    async def test_invalid_certificate_during_query_is_not_expiry_or_login_loss(self):
        self.after[METADATA] = lambda: self.certificate_error(62)
        with self.assertRaises(api.ConnectorFailure) as caught:
            await self.invoke()
        self.assertEqual(caught.exception.ew_error, "ew_material_tls_invalid")
        self.assert_personal_calls(IDENTITY, METADATA)
        self.assertEqual(ew_tls.recent_login_issue(ORIGIN), "invalid")
        with patch.object(ew_tls.time, "monotonic", return_value=time.monotonic() + 61):
            self.assertIsNone(ew_tls.recent_login_issue(ORIGIN))

    async def test_personal_binding_does_not_inherit_login_outage(self):
        ew_tls.observe_login(ORIGIN, "expired")
        self.bind()
        item = next(i for i in (await self.service.catalog(self.actor))["items"] if i["plugin_key"] == ew.MATERIAL)
        self.assertEqual(item["status"], "ready")
        await self.invoke()
        self.assertEqual(self.calls, [(MANUAL_ORIGIN + METADATA, MANUAL_KEY)])

    async def test_generic_connection_error_is_not_a_certificate_signal(self):
        def fail():
            raise httpx.ConnectError("certificate has expired")
        self.after[IDENTITY] = fail
        with self.assertRaises(api.ConnectorFailure) as caught:
            await self.invoke()
        self.assertEqual(caught.exception.ew_error, "ew_unavailable")
        self.assertIsNone(ew_tls.recent_login_issue(ORIGIN))
        cycle = RuntimeError()
        cycle.__context__ = cycle
        self.assertIsNone(ew_tls.certificate_failure(cycle))

    async def test_current_session_identity_precedes_every_material_lookup(self):
        for _ in range(2):
            reply = await self.invoke()
            self.assertEqual(reply["result"], self.result)
            for private in (TOKEN, self.actor.auth_session_id, "private-fixture"):
                self.assertNotIn(private, json.dumps(reply))
        self.assert_personal_calls(IDENTITY, METADATA, IDENTITY, METADATA)
        self.assertGreaterEqual(self.credential.await_count, 2)
        for invocation in self.credential.await_args_list:
            self.assertEqual(invocation.args, (self.actor.auth_session_id, self.actor.user_no, self.actor.account_no))
        self.service.store.change_ew_binding.assert_not_awaited()

    async def test_second_employee_in_same_gateway_uses_only_their_session(self):
        await self.invoke()
        other_key = "tk-" + "b2" * 32
        self.current = self.actor = TrustedActor("EMP002", "EMP002", "other", (), "other-session")
        self.identity = {"username": self.actor.user_no}
        self.credential.return_value = PersonalCredential(self.actor.user_no, other_key, time.time() + 600)
        await self.invoke()
        self.credential.assert_awaited_with("other-session", "EMP002", "EMP002")
        self.assertEqual(self.calls, [(ORIGIN + path, key) for key in (TOKEN, other_key)
                                     for path in (IDENTITY, METADATA)])

    async def test_research_uses_login_for_material_only(self):
        self.grants = {"technical-research", ew.KNOWLEDGE}
        for skill in self.grants:
            await self.denied(skill, "list_repos")
        self.credential.assert_not_awaited()
        self.assertFalse(self.calls)
        self.bind(ew.KNOWLEDGE)
        await self.invoke("technical-research")
        self.assert_personal_calls(IDENTITY, METADATA)

    async def test_each_material_skill_uses_only_its_own_grant(self):
        # Datasheet search is the common operation across all seven material skills.
        self.result = {"items": [{"name": "fixture-datasheet"}]}
        for skill in (ew.MATERIAL, "material-alternatives", "datasheet-assistant", "bom-draft",
                      "bom-optimization", "component-compare", "technical-research"):
            with self.subTest(skill=skill):
                self.calls.clear()
                self.grants = {skill}
                items = {r["plugin_key"] for r in (await self.service.catalog(self.actor))["items"]}
                self.assertEqual(items, {skill, "web-search"})
                reply = await self.invoke(skill, "search_datasheets", q="fixture")
                self.assertEqual(reply["result"], self.result)
                if skill != ew.MATERIAL:
                    await self.denied(ew.MATERIAL)
                if skill == "datasheet-assistant":
                    await self.denied(skill, "categories")
                self.assert_personal_calls(IDENTITY, DATASHEETS)

    async def test_settings_hide_only_the_unbound_material_form(self):
        self.grants = {ew.MATERIAL, ew.KNOWLEDGE}
        page = (await ew_credentials.page(self.actor, self.service)).body.decode()
        self.assertIn("TokenKey", page)
        self.assertNotIn(f'name="connector" value="{ew.MATERIAL}"', page)
        self.assertIn(f'name="connector" value="{ew.KNOWLEDGE}"', page)
        self.assertEqual(page.count('name="key"'), 1)
        self.bind()
        bound = (await ew_credentials.page(self.actor, self.service)).body.decode()
        self.assertIn(f'name="connector" value="{ew.MATERIAL}"', bound)
        self.assertIn('value="remove"', bound)
        self.assertEqual(bound.count('name="key"'), 2)
        for private in (TOKEN, MANUAL_KEY, self.actor.auth_session_id):
            self.assertNotIn(private, page + bound)
        self.credential.assert_not_awaited()
        self.assertFalse(self.calls)

    async def test_disabled_preserves_manual_and_opt_in_managed_paths(self):
        del os.environ["MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN"]
        await self.denied()
        page = (await ew_credentials.page(self.actor, self.service)).body.decode()
        self.assertIn(f'name="connector" value="{ew.MATERIAL}"', page)
        self.assertIn('name="key"', page)
        self.assertNotIn("TokenKey", page)
        self.enable_managed_key()
        await self.invoke()
        self.bind()
        await self.invoke()
        self.assertEqual(self.calls, [(MANUAL_ORIGIN + METADATA, "fixture-service-key"),
                                      (MANUAL_ORIGIN + METADATA, MANUAL_KEY)])
        self.credential.assert_not_awaited()

    async def test_catalog_never_uses_a_credential_or_calls_ew(self):
        self.grants = {ew.MATERIAL, "technical-research", ew.KNOWLEDGE}
        items = {r["plugin_key"]: r for r in (await self.service.catalog(self.actor))["items"]}
        self.assertEqual(items[ew.MATERIAL]["status"], "ready")
        self.assertEqual(items[ew.KNOWLEDGE]["status"], "not_configured")
        tools = {t["name"] for t in items["technical-research"]["tools"] if t["available"]}
        self.assertIn("categories", tools)
        self.assertNotIn("list_repos", tools)
        self.assertNotIn(TOKEN, json.dumps(items))
        self.credential.assert_not_awaited()
        self.assertFalse(self.calls)

    async def test_no_grant_or_offline_mode_blocks_before_session_lookup(self):
        self.grants.clear()
        await self.denied()
        self.grants.add(ew.MATERIAL)
        self.current = self.actor = replace(self.actor, task_network_mode="restricted")
        await self.denied()
        self.credential.assert_not_awaited()
        self.assertFalse(self.calls)

    async def test_missing_or_unverified_session_cannot_send_credentials(self):
        body = api.InvokeRequest(connector=ew.MATERIAL, action="categories", request_id=uuid4())
        for actor, validate in (
            (self.actor, None),
            (self.actor, AsyncMock(side_effect=iam.IAMFailure(401, "desktop_session_expired"))),
            (self.actor, AsyncMock(return_value=replace(self.actor, auth_session_id="other-session"))),
            (replace(self.actor, auth_session_id=""), AsyncMock(return_value=self.actor)),
            (replace(self.actor, account_no="EMP002"), AsyncMock(return_value=self.actor)),
        ):
            with self.assertRaises(api.ConnectorFailure):
                await self.service.invoke(actor, body, actor_validator=validate)
        self.credential.assert_not_awaited()
        self.assertFalse(self.calls)

    async def test_no_approved_https_target_never_sends_key_to_legacy_origin(self):
        for target in ("", "http://ew.example.org", ORIGIN + "/other", ORIGIN + "?fixture=1"):
            with self.subTest(target=target):
                os.environ["MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN"] = target
                await self.denied()
        self.assertFalse(self.calls)

    async def test_login_expiry_and_wrong_employee_never_reach_ew(self):
        self.credential.side_effect = iam.IAMFailure(401, "iam_session_expired")
        await self.denied()
        self.credential.assert_awaited()
        self.credential.side_effect = None
        for user, expires in ((self.actor.user_no, time.time() - 10), ("EMP002", time.time() + 600)):
            self.credential.return_value = PersonalCredential(user, TOKEN, expires)
            await self.denied()
        self.assertFalse(self.calls)

    async def test_manual_binding_takes_priority_even_on_auth_failure(self):
        self.bind()
        await self.invoke()
        self.overrides[METADATA] = httpx.Response(401, text=MANUAL_KEY)
        await self.denied()
        self.assertEqual(self.calls, [(MANUAL_ORIGIN + METADATA, MANUAL_KEY)] * 2)
        self.credential.assert_not_awaited()

    async def test_corrupt_manual_binding_cannot_be_treated_as_absent(self):
        self.bindings[self.actor.user_no, ew.MATERIAL] = "invalid-ciphertext"
        await self.denied()
        self.credential.assert_not_awaited()
        self.assertFalse(self.calls)

    async def test_nested_identity_accepted_only_when_consistent(self):
        for identity in ({"user": {"username": "EMP001"}},
                         {"username": "EMP001", "user": {"username": "EMP001"}}):
            self.calls.clear()
            self.identity = identity
            await self.invoke()
            self.assert_personal_calls(IDENTITY, METADATA)

    async def test_missing_foreign_or_ambiguous_ew_identity_stops_before_material_query(self):
        for identity in ({}, {"username": "EMP002"}, {"username": None}, {"username": "EMP001 "},
                         {"username": "ＥMP001"}, {"username": "EMP001", "user": None},
                         {"username": "EMP001", "user": {"username": "EMP002"}},
                         {"username": "EMP002", "user": {"username": "EMP001"}}):
            with self.subTest(identity=identity):
                self.calls.clear()
                self.identity = identity
                await self.denied()
                self.assert_personal_calls(IDENTITY)

    async def test_ambiguous_identity_and_non_tokenkey_mode_block_access(self):
        self.overrides[IDENTITY] = httpx.Response(200, headers={"Content-Type": "application/json"},
            content=b'{"code":0,"data":{"username":"EMP002","username":"EMP001"}}')
        await self.denied()
        self.assert_personal_calls(IDENTITY)
        self.calls.clear()
        self.overrides.clear()
        self.identity = {"username": "emp001"}
        await self.denied()
        self.assert_personal_calls(IDENTITY)
        self.calls.clear()
        os.environ["IAM_IDENTITY_MODE"] = "directory"
        await self.denied()
        self.assertFalse(self.calls)

    async def test_upstream_rejection_or_redirect_never_retries_another_identity(self):
        # Make a valid managed fallback available in memory. Even reading it is a failure.
        secret_path = self.enable_managed_key()
        for path, status in ((IDENTITY, 401), (IDENTITY, 302), (METADATA, 403)):
            with self.subTest(path=path, status=status):
                self.calls.clear()
                self.overrides = {path: httpx.Response(status, text=TOKEN, headers={"Location": MANUAL_ORIGIN})}
                await self.denied()
                expected = (IDENTITY,) if path == IDENTITY else (IDENTITY, METADATA)
                self.assert_personal_calls(*expected)
                secret_path.assert_not_called()

    async def test_echoed_key_in_allowed_field_cannot_leave_gateway(self):
        self.result = {"categories": [{"name": TOKEN}]}
        await self.denied()
        self.assert_personal_calls(IDENTITY, METADATA)

    async def test_changed_session_during_query_discards_result(self):
        self.after[METADATA] = lambda: setattr(self, "current", replace(self.actor, auth_session_id="new-session"))
        await self.denied()
        self.assert_personal_calls(IDENTITY, METADATA)

    async def test_revocation_during_credential_lookup_stops_before_first_request(self):
        async def revoke(*args):
            self.grants.clear()
            return self.credential.return_value

        self.credential.side_effect = revoke
        await self.denied()
        self.credential.assert_awaited()
        self.assertFalse(self.calls)

    async def test_revocation_or_session_change_during_identity_check_stops_lookup(self):
        def logout():
            self.current = None

        for change in (self.grants.clear, self.bind, logout):
            with self.subTest(change=change.__name__):
                self.calls.clear()
                self.grants.add(ew.MATERIAL)
                self.bindings.clear()
                self.after[IDENTITY] = change
                await self.denied()
                self.assert_personal_calls(IDENTITY)

    async def test_changed_approved_origin_during_identity_check_stops_lookup(self):
        def change_origin():
            os.environ["MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN"] = "https://changed.invalid"

        self.after[IDENTITY] = change_origin
        await self.denied()
        self.assert_personal_calls(IDENTITY)

    async def test_credential_deadline_checked_before_query_and_before_return(self):
        deadline = self.credential.return_value.expires_at
        for phase in (IDENTITY, METADATA):
            with self.subTest(phase=phase), patch.object(ew, "time") as clock:
                clock.time.return_value = deadline - 1
                self.calls.clear()
                self.after = {phase: lambda: setattr(clock.time, "return_value", deadline)}
                await self.denied()
                expected = (IDENTITY,) if phase == IDENTITY else (IDENTITY, METADATA)
                self.assert_personal_calls(*expected)

    async def test_revocation_or_manual_rebinding_during_query_discards_result(self):
        for change in (self.grants.clear, self.bind):
            self.calls.clear()
            self.grants.add(ew.MATERIAL)
            self.after[METADATA] = change
            await self.denied()
            self.assert_personal_calls(IDENTITY, METADATA)
