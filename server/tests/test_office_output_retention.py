"""Exercise active and expired downloads in the Office service's Linux runtime."""
import asyncio
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest


def load_service():
    path = Path(__file__).resolve().parents[1] / "office/services/office-service/app.py"
    spec = importlib.util.spec_from_file_location("office_transfer_service", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class OutputRetention(unittest.IsolatedAsyncioTestCase):
    async def test_expiration_during_download_and_disconnect(self):
        office = load_service()
        with tempfile.TemporaryDirectory() as temp:
            config = office.Config(root=Path(temp) / "jobs", ttl_seconds=30)
            service = office.OfficeService(config, b"fixture", None)
            job_dir = config.root / ("a" * 32)
            job_dir.mkdir(parents=True)
            body = bytes(range(256)) * 8192
            (job_dir / "sample.bin").write_bytes(body)
            identity = ("0" * 64, "1" * 64)
            job = office.Job(job_dir.name, *identity, {}, [], job_dir, len(body))
            checksum = hashlib.sha256(body).hexdigest()
            job.outputs = [{"id": "0", "path": "sample.bin", "size_bytes": len(body), "sha256": checksum}]
            job.state = "succeeded"
            job.finished = time.monotonic()
            service.jobs[job.id] = job
            app = office.create_app(config, secret=b"fixture")
            app.state.office = service
            endpoint = next(route.endpoint for route in app.routes if route.path.endswith("/outputs/{output_id}"))
            request = SimpleNamespace(state=SimpleNamespace(identity=identity))
            first = await endpoint(job.id, "0", request)
            second = await endpoint(job.id, "0", request)
            scope = {"type": "http", "method": "GET", "asgi": {"version": "3.0", "spec_version": "2.4"}}
            delivered = bytearray()

            async def receive():
                await asyncio.Event().wait()

            async def send(event):
                if event["type"] == "http.response.body" and event.get("body"):
                    if not delivered:
                        job.finished -= config.ttl_seconds + 1
                        await service.reap()
                        with self.assertRaises(office.HTTPException) as expired:
                            await endpoint(job.id, "0", request)
                        self.assertEqual(expired.exception.status_code, 404)
                    delivered.extend(event["body"])

            connection_started = asyncio.Event()

            async def wait_for_client(event):
                connection_started.set()
                await asyncio.Event().wait()

            await first(scope, receive, send)
            self.assertEqual(hashlib.sha256(delivered).hexdigest(), checksum)
            await service.reap()
            self.assertTrue(job_dir.is_dir())
            transfer = asyncio.create_task(second(scope, receive, wait_for_client))
            await asyncio.wait_for(connection_started.wait(), timeout=5)
            transfer.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await transfer
            await service.reap()
            self.assertNotIn(job.id, service.jobs)
            self.assertFalse(job_dir.exists())


if __name__ == "__main__":
    unittest.main()
