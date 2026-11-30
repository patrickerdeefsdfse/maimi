import asyncio
from collections import Counter
from unittest import IsolatedAsyncioTestCase

from test_sales_batch_gateway import Batch, sales_orders
from maimi_projects.service import ProjectFailure


class RouteTests(IsolatedAsyncioTestCase):
    async def test_small_original_auxiliary_and_primary_work_overlap(self):
        batch = Batch(4, 4)
        original = batch.sales_orders
        overlap = asyncio.Event()
        primary = set()
        hint_calls = []
        stage_calls = []

        async def record(ref):
            item, origin = await batch.record(ref)
            item["ref"]["bytes"] = 7
            return item, origin

        async def evidence(name, data):
            self.assertEqual(data, b"fixture")
            i = batch.names.index(name)
            hint_calls.append(i)
            if i >= 2 and 0 in primary:
                overlap.set()
            return f"hint-{i}"

        async def call(action, args, *, prepared_image_text=None):
            if action == "stage_file":
                index = args["index"]
                self.assertEqual(prepared_image_text, f"hint-{index}")
                primary.add(index)
                stage_calls.append(index)
                if index == 0:
                    await asyncio.wait_for(overlap.wait(), 1)
            try:
                return await original(action, args)
            finally:
                if action == "stage_file":
                    primary.remove(index)

        call.can_read_image = lambda name: name.endswith(".png")
        call.image_evidence = evidence
        batch.sales_orders = call
        batch.files.record = record
        card = await batch.run()
        self.assertEqual(Counter(hint_calls), Counter(range(4)))
        self.assertEqual(Counter(stage_calls), Counter(range(4)))
        self.assertEqual(len(card["order_editors"]), 4)
        self.assertEqual(batch.high, 2)

    async def test_resume_keeps_files_finished_before_a_slow_first_file(self):
        batch = Batch(4, 2)
        invoke = batch.sales_orders
        original_put = batch.put
        later = asyncio.Event()
        attempts = []

        async def call(action, args):
            if action == "stage_file":
                attempts.append(args["index"])
                if args["index"] == 0 and not later.is_set():
                    await later.wait()
                    raise RuntimeError("interrupted for regression")
            return await invoke(action, args)

        async def put(ctx, key, value):
            await original_put(ctx, key, value)
            if value.get("completed_ahead") == [1, 2]:
                later.set()

        batch.sales_orders = call
        batch.state.put = put
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            await asyncio.wait_for(batch.run(), 2)
        attempts.clear()
        card = await batch.run()
        self.assertEqual(len(card["sales_batch_rows"]), 2)
        self.assertNotIn(1, attempts)
        self.assertNotIn(2, attempts)

    async def test_confidential_scope_never_reads_office(self):
        batch = Batch(4, 2)
        original = batch.sales_orders
        async def call(action, args):
            return await original(action, args)
        call.can_read_image = lambda name: False
        async def forbidden(*args):
            self.fail("Office prefetch for a restricted task")
        call.image_evidence = forbidden
        batch.sales_orders = call
        self.assertEqual(len((await batch.run())["order_editors"]), 2)
        self.assertEqual(sorted(batch.read_indices), list(range(4)))

    async def test_prefetch_failure_and_stale_bytes_fall_back_to_original(self):
        batch = Batch(4, 2)
        original = batch.sales_orders
        reads = Counter()
        async def record(ref):
            item, origin = await batch.record(ref)
            item["ref"]["bytes"] = 7
            return item, origin
        async def read(ctx, ref, limit):
            index = batch.refs.index(ref)
            reads[index] += 1
            if index == 2 and limit == sales_orders.PREFETCH_IMAGE_BYTES:
                raise ProjectFailure(404,"project_attachment_not_found")
            data = b"old" if index == 3 and limit == sales_orders.PREFETCH_IMAGE_BYTES else b"current"
            return {"name":batch.names[index], "data":data}
        async def evidence(name, data):
            return data.decode()
        async def call(action, args, *, prepared_image_text=None):
            if action == "stage_file":
                self.assertEqual(prepared_image_text, "current")
            return await original(action,args)
        call.can_read_image = lambda name: name.endswith(".png")
        call.image_evidence = evidence
        batch.sales_orders = call
        batch.files.record, batch.files.read = record, read
        card = await batch.run()
        self.assertEqual(card["sales_batch_failures"], [])
        self.assertEqual(reads[2],2)
        self.assertEqual(reads[3],2)
