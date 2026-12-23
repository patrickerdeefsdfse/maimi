"""The native router sends a single job, and only its owner's original files may be staged."""
import asyncio
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"gateway"))
from app.sales_order_transport import OrderCallFailed
from maimi_projects import sales_orders
from maimi_projects.service import ProjectFailure


class Batch:
    def __init__(self, count, drafts, *, fail=(), slow_review=(), lost_reply=()):
        self.batch = str(uuid4())
        self.refs = ["pjf_"+str(i).zfill(32) for i in range(count)]
        self.names=[f"order{i}.png" for i in range(count)]
        self.read_indices=[]
        self.orders = [str(i).zfill(32) for i in range(drafts)]
        self.fail, self.slow_review, self.lost = set(fail), set(slow_review), set(lost_reply)
        self.accepted = set()
        self.reviews = []
        self.active = self.high = self.completed = 0
        self.origin = "native_message"
        self.hints = []
        self.files=SimpleNamespace(record=self.record,read=self.read)
        self.checkpoints={}
        self.state=SimpleNamespace(get=self.get,put=self.put)
        self._authorize=AsyncMock()
        self.ctx=object()

    async def get(self,ctx,key):
        return deepcopy(self.checkpoints.get((ctx,key)))

    async def put(self,ctx,key,value):
        self.checkpoints[(ctx,key)]=deepcopy(value)

    async def record(self, ref):
        i=self.refs.index(ref)
        return {"ref":{"name":self.names[i]}}, self.origin

    async def read(self, ctx, ref, limit):
        assert ctx is self.ctx
        i=self.refs.index(ref)
        self.read_indices.append(i)
        return {"name":self.names[i],"data":b"fixture"}

    async def sales_orders(self, action, args):
        if action=="stage_file":
            self.active+=1
            self.high=max(self.high,self.active)
            try:
                await asyncio.sleep(0.006)
                i=args["index"]
                assert self.refs[i]==args["origin_id"] and args["batch_id"]==self.batch and args["count"]==len(self.refs)
                self.hints.append(args.get("chat_text",""))
                if i in self.fail: raise OrderCallFailed("synthetic failure")
                self.accepted.add(i)
                if i in self.lost: raise OrderCallFailed("simulated lost receipt")
                return {"staged":True,"index":i}
            finally:
                self.active-=1
        if action=="finish_batch":
            assert args["include_index"] and set(args["skipped"])==self.fail|self.lost
            self.completed+=1
            return {"order_ids":self.orders,"missing_indices":sorted(set(range(len(self.refs)))-self.accepted),
                    "orders":[{"order_id":rid,"customer_po":"PO-"+rid[-2:],"customer_name":"Fixture",
                               "source_names":["example.pdf"],"status":"review"} for rid in self.orders]}
        if action=="review":
            rid=args["order_id"];self.reviews.append(rid)
            if rid in self.slow_review: raise OrderCallFailed("temporarily unavailable")
            return {"id":rid,"status":"review","revision":1,"order":{"customer_po":"PO-"+rid[-2:],"lines":[{"quantity":1}]},
                    "can_prepare":False,"source_names":["example.pdf"],"warnings":[]}
        raise AssertionError("Unexpected write or other operation: "+action)

    async def run(self):
        return (await sales_orders.invoke(self,self.ctx,"recognize_batch",{"batch_id":self.batch,"attachment_ids":self.refs}))["project_result"]


class BatchTests(IsolatedAsyncioTestCase):
    async def test_test_target_warning_is_local_to_each_review_card(self):
        batch = Batch(1, 3)
        original = batch.sales_orders
        async def reply(action, args):
            value = await original(action, args)
            if action == "review":
                value["warnings"] = ["请核对原件"]
                if value["id"] == batch.orders[0]:
                    value["oracle_environment"] = "test"
                elif value["id"] == batch.orders[1]:
                    value["oracle_environment"] = "production"
            return value
        batch.sales_orders = reply
        card = await batch.run()
        for i, editor in enumerate(card["order_editors"]):
            expected = [sales_orders.TEST_ORDER_NOTICE] if i == 0 else []
            self.assertEqual(editor["warnings"], expected + ["请核对原件"])
            self.assertFalse(editor["can_prepare"])
        self.assertEqual(len(card["order_editors"]), 3)
        self.assertEqual([a["action"] for a in card["actions"]], ["confirm_order"] * 3)
        self.assertEqual(["测试" in a["label"] for a in card["actions"]], [True, False, False])

    async def test_approval_cards_only_render_known_environment_and_error_codes(self):
        from maimi_projects import order_approvals as review
        ctx = SimpleNamespace(source="human")
        service = SimpleNamespace(_save_result=AsyncMock(side_effect=lambda _, card:card))
        args = {"review_id":"1" * 32}
        for environment in ("test","production","unconfigured",None,"synthetic diagnostic"):
            reply = {"approved":False,"oracle_environment":environment,
                     "booking_state":"rejected","message":"synthetic diagnostic"}
            service.sales_orders = AsyncMock(return_value=reply)
            card = await review.invoke(service,ctx,"approve",args)
            self.assertEqual(card["status"],"failed")
            self.assertEqual(card["summary"].count("测试单据不得用于正式业务"),int(environment=="test"))
            self.assertIn("审核失败",card["summary"])
            self.assertNotIn("synthetic diagnostic",str(card))
            self.assertEqual(card["actions"],[])
        service.sales_orders=AsyncMock(side_effect=OrderCallFailed("synthetic diagnostic"))
        denied = await review.invoke(service,ctx,"approve",args)
        self.assertNotIn("synthetic diagnostic",str(denied))
        self.assertEqual(denied["status"],"failed")

    async def test_single_file_and_many_content_orders(self):
        batch=Batch(1,2); card=await batch.run()
        self.assertEqual(batch.high,1)
        self.assertEqual([e["order_id"] for e in card["order_editors"]],batch.orders)
        self.assertEqual([row["order_id"] for row in card["sales_batch_rows"]],batch.orders)

    async def test_twenty_mixed_files_partial_failure_and_lost_receipt(self):
        batch=Batch(20,21,fail=[7],lost_reply=[5])
        card=await batch.run()
        self.assertEqual(batch.high,2)
        self.assertEqual(batch.completed,1)
        self.assertEqual(card["sales_batch_failures"],[{"index":7,"stage":"recognition","name":"order7.png"}])
        self.assertEqual([row["order_id"] for row in card["sales_batch_rows"]],batch.orders)
        self.assertEqual(set(batch.reviews),set(batch.orders[:4]))
        self.assertEqual({a["arguments"]["order_id"] for a in card["actions"] if a["action"]=="review"},set(batch.orders[4:]))
        self.assertFalse(any(row["can_prepare"] for row in card["sales_batch_rows"][:4]))
        self.assertEqual(card["sales_order_refs"],batch.orders)

    async def test_reference_timeout_still_keeps_order(self):
        batch=Batch(2,2,slow_review=["0".zfill(32)])
        card=await batch.run()
        self.assertEqual(len(card["sales_batch_rows"]),2)
        self.assertEqual(card["sales_batch_rows"][0]["status"],"review_deferred")
        self.assertEqual(card["order_editors"][0]["order_id"],batch.orders[1])
        self.assertEqual(card["sales_batch_failures"],[])

    async def test_result_is_visible_when_every_file_fails(self):
        batch=Batch(2,0,fail=[0,1]); card=await batch.run()
        self.assertEqual(card["status"],"failed")
        self.assertEqual([x["name"] for x in card["sales_batch_failures"]],["order0.png","order1.png"])

    async def test_generated_or_forged_file_denied_before_extraction(self):
        batch=Batch(2,0);batch.origin="project_output"
        with self.assertRaisesRegex(ProjectFailure,"project_order_user_attachment_required"): await batch.run()
        self.assertEqual(batch.completed,0);self.assertFalse(batch.accepted)

    async def test_message_currency_reaches_each_file(self):
        batch=Batch(2,1)
        await sales_orders.invoke(batch,batch.ctx,"recognize_batch",{"batch_id":batch.batch,
                                  "attachment_ids":batch.refs,"chat_text":"两张均用美元"})
        self.assertEqual(batch.hints,["两张均用美元","两张均用美元"])

    async def test_slow_pairs_stay_resumable_with_no_repeat_or_create(self):
        batch=Batch(20,21,fail=[3],lost_reply=[4])
        async def step(extra):
            return await sales_orders.invoke(batch,batch.ctx,"recognize_batch",{"batch_id":batch.batch,**extra})
        registration=await step({"attachment_ids":batch.refs,"chat_text":"USD","start_only":True})
        self.assertEqual(registration["order_result"],{"next_index":0})
        self.assertFalse(batch.accepted)
        with patch.object(sales_orders,"BATCH_WINDOW_SECONDS",0):
            for until in range(2,21,2):
                result=await step({})
                self.assertEqual(result["order_result"],{"next_index":until})
                self.assertEqual(result["project_result"]["actions"][0]["arguments"],{"batch_id":batch.batch})
        final=await step({})
        self.assertEqual(final["project_result"]["sales_batch_failures"],[{"index":3,"name":"order3.png","stage":"recognition"}])
        self.assertEqual(len(final["project_result"]["sales_batch_rows"]),21)
        self.assertEqual(batch.hints,["USD"]*20)
        self.assertEqual(batch.completed,1)

    async def test_saved_manifest_cannot_change_files_or_owner(self):
        batch=Batch(3,1)
        await sales_orders.invoke(batch,batch.ctx,"recognize_batch",{"batch_id":batch.batch,
                                 "attachment_ids":batch.refs,"start_only":True})
        with self.assertRaisesRegex(ProjectFailure,"project_arguments_invalid"):
            await sales_orders.invoke(batch,batch.ctx,"recognize_batch",{"batch_id":batch.batch,"attachment_ids":batch.refs[::-1]})
        with self.assertRaisesRegex(ProjectFailure,"project_arguments_invalid"):
            await sales_orders.invoke(batch,object(),"recognize_batch",{"batch_id":batch.batch})
        self.assertFalse(batch.accepted)

    async def test_supported_mix_and_unsupported_share_one_table_after_resume(self):
        batch=Batch(7,3,fail=[1,4,5])
        batch.names=["a.PDF","old.xls","c.XLSX","d.PNG","scan.unknown","f.jpg","g.xlsm"]
        async def invoke(extra):
            return await sales_orders.invoke(batch,batch.ctx,"recognize_batch",{"batch_id":batch.batch,**extra})
        result=await invoke({"attachment_ids":batch.refs,"start_only":True})
        action=result["project_result"]["actions"][0]
        with patch.object(sales_orders,"BATCH_WINDOW_SECONDS",0):
            for end in [2,4,6,7]:
                assert action["action"]=="recognize_batch"
                result=await sales_orders.invoke(batch,batch.ctx,action["action"],action["arguments"])
                self.assertEqual(result["order_result"]["next_index"],end)
                action=result["project_result"]["actions"][0]
        result=await invoke({})
        self.assertEqual(len(result["project_result"]["sales_batch_rows"]),3)
        self.assertEqual([(r["name"],r["stage"]) for r in result["project_result"]["sales_batch_failures"]],
                         [("old.xls","unsupported"),("scan.unknown","unsupported"),("f.jpg","recognition")])
        self.assertEqual(sorted(batch.read_indices),[0,2,3,5,6])

    async def test_only_unsupported_keep_filenames_without_reading_any_contents(self):
        batch=Batch(2,0);batch.names=["archive.zip","notes.rtf"]
        card=await batch.run()
        self.assertEqual([f["name"] for f in card["sales_batch_failures"]],batch.names)
        self.assertEqual([f["stage"] for f in card["sales_batch_failures"]],["unsupported","unsupported"])
        self.assertEqual(batch.read_indices,[]);self.assertEqual(batch.completed,0)

    async def test_over_limit_and_invalid_batch_denied_before_read(self):
        batch=Batch(21,1)
        with self.assertRaisesRegex(ProjectFailure,"project_arguments_invalid"): await batch.run()
        self.assertEqual(batch.high,0)
        batch=Batch(1,1);batch.batch="bad"
        with self.assertRaisesRegex(ProjectFailure,"project_arguments_invalid"): await batch.run()

    async def test_revocation_cancels_inflight_sibling(self):
        called=asyncio.Event(); cancelled=asyncio.Event()
        async def op(i,val):
            if i==0:
                await called.wait();raise ProjectFailure(403,"revoked")
            try:
                called.set();await asyncio.Event().wait()
            finally:cancelled.set()
        with self.assertRaisesRegex(ProjectFailure,"revoked"):
            await sales_orders.map_order_files([1,2,3],op)
        self.assertTrue(cancelled.is_set())
