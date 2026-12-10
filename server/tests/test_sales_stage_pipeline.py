import asyncio
from unittest import IsolatedAsyncioTestCase

from test_sales_batch_gateway import Batch, sales_orders


class RouteTests(IsolatedAsyncioTestCase):
    async def test_each_format_uses_original_bytes_once(self):
        import base64
        batch = Batch(3, 3)
        batch.names = ["order.png", "order.pdf", "order.xlsx"]
        original = batch.sales_orders
        staged = []

        async def call(action, args):
            if action == "stage_file":
                staged.append((args["name"], base64.b64decode(args["data"])))
            return await original(action, args)
        batch.sales_orders = call
        card = await batch.run()
        self.assertCountEqual(staged, [(name, b"fixture") for name in batch.names])
        self.assertEqual(sorted(batch.read_indices), [0, 1, 2])
        self.assertEqual(len(card["order_editors"]), 3)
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
