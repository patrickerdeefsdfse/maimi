import asyncio
import time
import unittest
from app import request_trace as trace


class TraceTest(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_streams_keep_separate_server_issued_ids(self):
        async def downstream(scope, receive, send):
            before = trace.current.get()
            await asyncio.sleep(0)
            self.assertEqual(before, trace.current.get())
            await send({'type':'http.response.start','status':503,'headers':[(trace.WIRE,b'upstream')]})
            await send({'type':'http.response.body','body':b'data'})

        async def request():
            output = []
            async def send(message):
                output.append(message)
            await trace.RequestTrace(downstream)({'type':'http','headers':[(trace.WIRE,b'client')]}, None, send)
            key, identifier = output[0]['headers'][0]
            self.assertEqual(key, trace.WIRE)
            self.assertRegex(identifier.decode(), '^[0-9a-f]{32}$')
            self.assertEqual(output[1]['body'], b'data')
            self.assertIsNone(trace.current.get())
            return identifier.decode()

        first, second = await asyncio.gather(request(),request())
        self.assertNotEqual(first,second)
        recent = {r[2] for r in trace.recent(int(time.time()))}
        self.assertTrue({first,second} <= recent)

    async def test_unhandled_exception_releases_context(self):
        async def fail(scope, receive, send):
            raise ValueError()
        scope = {'type':'http'}
        with self.assertRaises(ValueError):
            await trace.RequestTrace(fail)(scope,None,None)
        self.assertRegex(scope['state']['maimi_trace_id'], '^[0-9a-f]{32}$')
        self.assertIsNone(trace.current.get())
