"""Exercise EW responses delivered as real HTTP byte streams."""
import gzip
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
from app import ew_readonly as ew


class Chunks(httpx.AsyncByteStream):
    def __init__(self, data):
        self.data = data
        self.closed = False

    async def __aiter__(self):
        for offset in range(0, len(self.data), 13):
            yield self.data[offset:offset + 13]

    async def aclose(self):
        self.closed = True


class EWResponseEncoding(unittest.IsolatedAsyncioTestCase):
    async def fetch(self, data, encoding):
        stream = Chunks(data)
        headers = {"Content-Type": "application/json"}
        if encoding is not None:
            headers["Content-Encoding"] = encoding

        def serve(request):
            return httpx.Response(200, headers=headers, stream=stream)

        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
                with (patch.object(ew, "_pool", return_value=client),
                      patch.object(ew, "_configuration", return_value=("http://ew.test", "fixture"))):
                    return await ew._Reader(ew.MATERIAL, "").fetch("GET", "metadata")
        finally:
            self.assertTrue(stream.closed)

    async def test_same_json_from_identity_and_gzip_at_decoded_limit(self):
        data = {"items": [{"description": "测量" * 5000}]}
        body = json.dumps({"code": 0, "data": data}).encode()
        with patch.object(ew, "MAX_BODY", len(body)):
            for encoding in (None, "identity", "GZip"):
                with self.subTest(encoding=encoding):
                    payload = gzip.compress(body) if encoding == "GZip" else body
                    self.assertEqual(await self.fetch(payload, encoding), data)

    async def test_reject_oversize_before_and_after_decompression(self):
        with patch.object(ew, "MAX_BODY", 128):
            for data in (gzip.compress(b"x" * 129), gzip.compress(bytes(range(180)))):
                with self.subTest(wire_bytes=len(data)), self.assertRaises(ew.EwFailure) as error:
                    await self.fetch(data, "gzip")
                self.assertEqual(error.exception.code, "ew_result_too_large")

    async def test_reject_incomplete_corrupt_and_unsupported_responses(self):
        body = gzip.compress(b'{"code":0,"data":{}}')
        for payload, encoding in (
            (body[:-1], "gzip"), (body[:-8] + bytes(8), "gzip"),
            (body + b"trailing data", "gzip"), (body, "br"), (body, "gzip, gzip")
        ):
            with self.subTest(encoding=encoding), self.assertRaises(ew.EwFailure) as error:
                await self.fetch(payload, encoding)
            self.assertEqual(error.exception.code, "ew_invalid_response")
