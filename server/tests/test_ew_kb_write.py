"""Only synthetic EW responses and employee identities. No upstream writes."""
import copy
import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app import ew_kb_write as kb


class ConfirmedWrites(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.actor = SimpleNamespace(user_no="M90000001")
        self.token = "ad"*32
        self.book = {"id":12,"code":"kb_fixture","mode":"basic","status":"published","datasource_id":17}
        self.doc = {"code":"kb_fixture","doc_title":"标题","content":"示例文本"}
        self.rows = {"code":"kb_fixture","table":"kb_fixture_docs","rows":[{"id":1,"title":"样例"}]}
        self.blue = {"code":"kb_fixture","datasource_id":17,"table":"kb_fixture_docs","key_column":"id",
                     "title_column":"title","fields":[{"name":"id","label":"编号","type":"integer"},
                                                     {"name":"title","label":"标题","type":"text"}]}
        self.store = SimpleNamespace(ew_binding=AsyncMock(return_value="sealed-fixture"))
        self.secrets = {"sealed-fixture":{"purpose":"ew-api-key","connector":kb.KNOWLEDGE,"key":"mock-fixture-key"},
                        "parse-fixture":{"purpose":"ew-kb-parse","connector":kb.KNOWLEDGE,
                                         "token":self.token,"code":self.book["code"]}}
        self.svc = SimpleNamespace(store=self.store,require_readonly_access=AsyncMock(),
                                   unseal=lambda owner,value:self.secrets[value] if owner == self.actor.user_no else None)
        self.me = {"user":{"username":self.actor.user_no,"role":"user"}}
        self.repo_list = {"mine":[self.book],"shared":[],"public":[]}
        self.manifest = {"tables":[{"table_name":"kb_fixture_docs","fields":[{"name":"id"},{"name":"title"}]}]}
        self.session = {"repo":{"id":12,"code":"kb_fixture","datasource_id":17},"blueprint":None,"versions":[]}
        self.reply = {"id":23,"doc_title":"标题","chunk_count":1,"content_chars":4}
        self.posts = []
        self.lookup = []
        self.start_patched(patch.object(kb,"origin_for",return_value="https://kb.example.invalid"))
        self.call = self.start_patched(patch.object(kb,"_call",new=AsyncMock(side_effect=self.request)))

    def start_patched(self,p):
        self.addCleanup(p.stop)
        return p.start()

    async def request(self, origin, method, path, headers, body=None):
        self.assertEqual(origin,"https://kb.example.invalid")
        if method == "POST":
            self.posts.append((path,headers,body))
            if isinstance(self.reply,Exception):
                raise self.reply
            return self.reply
        self.lookup.append((path,headers))
        return {"auth/me":self.me, "kb/my-repos":self.repo_list, "kb/kb_fixture/manifest":self.manifest,
                "kb/build/"+self.token+"/session":self.session}[path]

    async def submit(self, action="basic_document", p=None, **kwargs):
        return await kb.write_confirmed(self.actor,self.svc,action,self.doc if p is None else p,**kwargs)

    async def test_target_list_pages_all_names_and_rechecks_rights_without_writes(self):
        mine = [{**self.book, "code": f"kb_{number}", "name": f"{number}-" + "🟢"*210}
                for number in range(315)]
        self.repo_list = {"mine": mine}
        first = await kb.list_write_targets(self.actor,self.svc)
        current = first
        pages, collected = 0, []
        while True:
            pages += 1
            self.assertLess(pages, 8)
            self.assertLessEqual(len(json.dumps(current,ensure_ascii=False).encode("utf-16-le")), 2*86000)
            self.assertEqual(current["total"],315)
            collected.extend((item["code"],item["name"]) for item in current["items"])
            if "continuation" not in current: break
            current = await kb.list_write_targets(self.actor,self.svc,**current["continuation"])
        self.assertGreater(pages,1)
        self.assertEqual(collected,[(row["code"],row["name"]) for row in mine])
        self.assertEqual(sum(path=="kb/my-repos" for path, _ in self.lookup),pages)
        mine.pop()
        with self.assertRaises(kb.EwFailure) as changed:
            await kb.list_write_targets(self.actor,self.svc,**first["continuation"])
        self.assertEqual(changed.exception.code,"ew_result_changed")
        self.me["user"]["username"]="foreign"
        with self.assertRaises(kb.KbWriteFailure):
            await kb.list_write_targets(self.actor,self.svc,**first["continuation"])
        self.assertFalse(self.posts)

    async def test_targets_match_actor_key_owner_mode_and_exact_code(self):
        self.repo_list = {"mine":[{**self.book,"name":"资料","private_metadata":"omit"},
                                  {**self.book,"code":"kb_rows","mode":"deep"},
                                  {**self.book,"code":"kb_plan","mode":"deep","status":"draft"},
                                  {**self.book,"code":"kb_disabled","status":"disabled"}],
                          "shared":[{**self.book,"code":"kb_shared"}],"public":[{**self.book,"code":"kb_public"}]}
        result = await kb.list_write_targets(self.actor,self.svc)
        self.assertEqual(result["total"],3)
        self.assertEqual([x["actions"] for x in result["items"]],[["basic_document"],["insert_rows"],["blueprint"]])
        self.assertEqual(result["items"][0]["name"],"资料")
        self.assertEqual(result["items"][2]["code"],"kb_plan")
        self.assertNotIn("private_metadata",str(result))
        self.assertFalse(result["truncated"])
        self.assertFalse(self.posts)
        self.me["user"]["username"]="foreign"
        with self.assertRaises(kb.KbWriteFailure):
            await kb.list_write_targets(self.actor,self.svc)

    async def test_upstream_explicit_superadmin_is_distinct_from_ordinary_admin(self):
        self.repo_list={"mine":[],"public":[self.book]}
        self.me["user"]["role"]="admin"
        self.assertEqual((await kb.list_write_targets(self.actor,self.svc))["total"],0)
        self.me["user"]["is_super_admin"]=True
        self.assertEqual((await kb.list_write_targets(self.actor,self.svc))["total"],1)
        self.reply=kb._denied()
        with self.assertRaises(kb.KbWriteFailure) as caught:
            await self.submit()
        self.assertFalse(caught.exception.outcome_unknown)
        self.assertEqual(len(self.posts),1)

    async def test_personal_write_with_validated_receipt(self):
        self.reply["arbitrary_upstream_data"] = "private"
        receipt = await self.submit(binding_fingerprint=hashlib.sha256(b"sealed-fixture").hexdigest())
        self.assertEqual(receipt,{"code":"kb_fixture","action":"basic_document","id":23,"chunk_count":1,"content_chars":4})
        self.assertEqual(self.posts,[("kb/kb_fixture/basic-docs",{"X-API-Key":"mock-fixture-key"},
                                     {"doc_title":"标题","content":"示例文本"})])
        self.assertEqual(self.svc.require_readonly_access.await_count,2)
        self.assertTrue(all(c.args == (self.actor.user_no,kb.KNOWLEDGE) for c in self.store.ew_binding.await_args_list))

    async def test_read_visibility_and_foreign_or_rotated_binding_are_insufficient(self):
        for group in ("shared","public"):
            self.repo_list = {"mine":[],group:[{**self.book,"my_level":"read"}]}
            with self.assertRaises(kb.KbWriteFailure) as caught:
                await self.submit()
            self.assertEqual(caught.exception.code,"kb_write_denied")
        self.repo_list = {"mine":[self.book]}
        self.me["user"]["username"] = "M90000002"
        with self.assertRaises(kb.KbWriteFailure):
            await self.submit()
        self.me["user"]["username"] = self.actor.user_no
        self.store.ew_binding.side_effect = ("sealed-fixture","replaced")
        with self.assertRaises(kb.KbWriteFailure) as caught:
            await self.submit()
        self.assertEqual(caught.exception.code,"kb_key_changed")
        self.assertEqual(self.posts,[])

    async def test_key_rotation_since_draft_blocks_even_preflight(self):
        with self.assertRaises(kb.KbWriteFailure) as caught:
            await self.submit(binding_fingerprint="0"*64)
        self.assertEqual(caught.exception.code,"kb_key_changed")
        self.call.assert_not_awaited()

    async def test_revocation_and_disabled_repo_have_no_upstream_write(self):
        self.book["status"] = "disabled"
        with self.assertRaises(kb.KbWriteFailure):
            await self.submit()
        self.book["status"] = "published"
        self.svc.require_readonly_access.side_effect = (None, RuntimeError("revoked"))
        with self.assertRaises(kb.KbWriteFailure) as caught:
            await self.submit()
        self.assertFalse(caught.exception.outcome_unknown)
        self.assertEqual(self.posts,[])

    async def test_wrong_mode_or_malformed_attachment_and_spoofed_uploader(self):
        self.book["mode"] = "deep"
        with self.assertRaises(kb.KbWriteFailure):
            await self.submit()
        for key in ("uploader","origin","api_key","parse_token","handler","url"):
            with self.subTest(key=key), self.assertRaises(kb.KbWriteFailure):
                await self.submit(p={**self.doc,key:"untrusted"})
        self.assertEqual(self.posts,[])

    async def test_network_and_invalid_receipt_are_unknown_and_never_retried(self):
        for result in (TimeoutError("fixture"),{},{"id":False,"chunk_count":1,"content_chars":4}):
            self.reply = result
            previous = len(self.posts)
            with self.assertRaises(kb.KbWriteFailure) as caught:
                await self.submit()
            self.assertTrue(caught.exception.outcome_unknown)
            self.assertEqual(len(self.posts),previous+1)

    async def test_rows_check_fresh_manifest_and_acknowledged_count(self):
        self.book["mode"] = "deep"
        self.reply = {"inserted":1}
        result = await self.submit("insert_rows",self.rows)
        self.assertEqual(result["inserted"],1)
        self.assertEqual(self.posts[-1][2], {"mode":"insert","rows":self.rows["rows"]})
        with self.assertRaises(kb.KbWriteFailure) as caught:
            await self.submit("insert_rows",{**self.rows,"rows":[{"new_field":1}]})
        self.assertEqual(caught.exception.code,"kb_field_mismatch")
        self.reply = {"inserted":2}
        with self.assertRaises(kb.KbWriteFailure) as caught:
            await self.submit("insert_rows",self.rows)
        self.assertTrue(caught.exception.outcome_unknown)

    async def test_blueprint_requires_repo_scoped_dual_token_and_only_saves_proposal(self):
        self.book.update(mode="deep",status="draft")
        self.reply = {"version":3,"other":"ignored"}
        with self.assertRaises(kb.KbWriteFailure):
            await self.submit("blueprint",self.blue)
        result = await self.submit("blueprint",self.blue,parse_binding="parse-fixture")
        path, headers, plan = self.posts[0]
        self.assertEqual(result,{"action":"blueprint","code":"kb_fixture","version":3})
        self.assertIn(("kb/build/"+self.token+"/session",{"X-KB-Parse-Token":self.token}),self.lookup)
        self.assertEqual(path, "kb/build/"+self.token+"/blueprint")
        self.assertEqual(headers, {"X-KB-Parse-Token":self.token})
        self.assertEqual(plan["repo"]["main_table"],"kb_fixture_docs")
        self.assertIn("CREATE TABLE `kb_fixture_docs`",plan["tables"][0]["ddl"])
        self.assertEqual(len(plan["scripts"]),1)
        self.assertNotIn(self.token,json.dumps(result))

    async def test_foreign_session_data_source_or_existing_blueprint_never_overwritten(self):
        self.book.update(mode="deep",status="draft")
        original = copy.deepcopy(self.session)
        for patch_session in ({"repo":{"id":13,"code":"kb_other","datasource_id":17}},
                              {"repo":{"id":12,"code":"kb_fixture","datasource_id":18}},
                              {"repo":{}},{"versions":[{"id":1}]},{"blueprint":{"tables":["old"]}}):
            self.session = {**original,**patch_session}
            with self.subTest(), self.assertRaises(kb.KbWriteFailure):
                await self.submit("blueprint",self.blue,parse_binding="parse-fixture")
        self.assertEqual(self.posts,[])

    async def test_drafts_do_not_accept_runnable_code_or_identifier_injection(self):
        for change in ({"scripts":["untrusted"]},{"table":"kb_x; DROP TABLE other"},{"ddl":"..."},
                       {"fields":[{"name":"id","label":"id","type":"integer"},{"name":"id","label":"X","type":"text"}]}):
            with self.assertRaises(kb.KbWriteFailure):
                kb.validate_draft("blueprint",{**self.blue,**change})
        with self.assertRaises(kb.KbWriteFailure):
            kb.validate_draft("insert_rows",{**self.rows,"rows":[{"a":float("nan")}]})
        with self.assertRaises(kb.KbWriteFailure):
            kb.validate_draft("insert_rows",{**self.rows,"rows":[{"id":1}]*501})
        with self.assertRaises(kb.KbWriteFailure):
            kb.validate_draft("publish",self.blue)


class WireSemantics(unittest.TestCase):
    def exchange(self,status,envelope):
        conn = Mock()
        reply = conn.getresponse.return_value
        reply.status = status
        reply.getheader.side_effect = lambda name,default: {"Content-Type":"application/json"}.get(name,default)
        reply.read.return_value = json.dumps(envelope).encode()
        with patch.object(kb.http.client,"HTTPConnection",return_value=conn), self.assertNoLogs("httpx","DEBUG"):
            return kb._request("http://kb.invalid","POST","kb/test/basic-docs",{"X-API-Key":"fixture-only"},{"x":1})

    def test_application_and_wire_status_failures_exclude_private_strings(self):
        for status,envelope,unknown in ((200,{"code":40300,"message":"private"},False),
                (403,{},False),(503,{},True),(302,{},True),(200,{"code":0,"data":[]},True)):
            with self.subTest(status=status),self.assertRaises(kb.KbWriteFailure) as caught:
                self.exchange(status,envelope)
            self.assertEqual(caught.exception.outcome_unknown,unknown)
            self.assertNotIn("private",str(caught.exception))
            self.assertNotIn("private",caught.exception.message)

    def test_no_arbitrary_upstream_destination_and_valid_envelope(self):
        self.assertEqual(self.exchange(201,{"code":0,"data":{"id":1}}),{"id":1})
