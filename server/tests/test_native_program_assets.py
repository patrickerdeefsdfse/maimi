import asyncio
import gzip
import hashlib
import json
import os
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from app import native_program_assets as assets
from app import personal_cloud as cloud
from app.iam_oauth import IAMFailure


class ScriptResponse:
    status_code = 200
    headers = {"content-type": "application/javascript"}

    def __init__(self, data):
        self.data = data

    async def aiter_raw(self):
        yield self.data


class NativeAssetTests(IsolatedAsyncioTestCase):
    def test_rc402_loader_has_independent_company_module_offset_and_pins(self):
        pins = next(values for values in assets.BATCHES.values() if assets._RC402_FIRST in values)
        offset, target, previous = assets._COMPANY_ROLLOVER[assets._RC402_FIRST]
        self.assertEqual((offset, previous), (959267, assets.WEB187_COMPANY))
        self.assertEqual(target, assets._RC402_WEB_FIRST)
        self.assertIn(target, pins)
        self.assertNotIn(assets._WEB_FIRST, pins)
        self.assertEqual(target[0], assets._RC402_FIRST[0] - previous[0] + len(assets._company_ui()))

    async def test_legacy_company_ui_direct_and_single_combo_require_exact_bytes(self):
        prior = b'prior module'
        pin = (len(prior), hashlib.sha256(prior).hexdigest())
        ui = assets._company_ui()
        raw, updated = prior + b';\n', ui + b';\n'
        first = (len(raw), hashlib.sha256(raw).hexdigest())
        latest = assets.SINGLE_SEGMENTS[assets.COMPANY_FILE][0]
        trailer = b'//# sourceMappingURL=??company.map&rev=123456789abc\n'
        combo = assets.ProgramBatch(frozenset((first, latest)), trailer)
        with patch.object(assets, 'WEB187_COMPANY', pin), \
                patch.dict(assets._COMPANY_ROLLOVER, {first: (0, latest, pin)}):
            for plan, old, expected in (({assets.COMPANY_FILE}, prior, ui),
                                        (combo, raw + trailer, updated + trailer)):
                validate = AsyncMock()
                body, tag = await assets.read_native_program(ScriptResponse(old), validate, plan)
                self.assertEqual(body, expected)
                self.assertEqual(tag, 'W/"' + hashlib.sha256(expected).hexdigest() + '"')
                validate.assert_awaited_once()
                changed = b'!' + old[1:]
                self.assertEqual(await assets.read_native_program(ScriptResponse(changed), validate, plan),
                                 (changed, None))

    if os.environ.get('MAIMI_RC402_BEFORE') and os.environ.get('MAIMI_RC402_AFTER'):
        async def test_real_rc402_worker_batches_match_rollover_bytes_and_trailers(self):
            from build_native_batches import build
            table = json.loads(Path(assets.__file__).with_name('native-batches.json').read_bytes())
            before, after = (Path(os.environ['MAIMI_RC402_' + tag]) for tag in ('BEFORE', 'AFTER'))
            self.assertEqual(build(before), table['0.4.0-rc.2'])
            self.assertEqual(build(after), {**table['0.4.0-rc.2'], **table['maimi-0.4.0-rc.2-web']})
            rows = lambda folder: json.loads((folder / 'results.json').read_bytes())['batches']
            latest = {row['query'].split('&rev=')[0]: row for row in rows(after)}
            self.assertEqual(len(latest), 3)
            for row in rows(before):
                query = row['query']
                plan = assets.native_program_plan('GET', '/plugins/', query, {})
                original = (before / (row['sha256'] + '.js')).read_bytes()
                replaced = latest[query.split('&rev=')[0]]
                current = (after / (replaced['sha256'] + '.js')).read_bytes()
                other = assets.native_program_plan('GET', '/plugins/', replaced['query'], {})
                wanted = current.removesuffix(other.trailer) + plan.trailer
                validate = AsyncMock()
                answer = await assets.read_native_program(ScriptResponse(original), validate, plan)
                self.assertEqual(answer, (wanted, 'W/"' + hashlib.sha256(wanted).hexdigest() + '"'))
                validate.assert_awaited_once()
                self.assertEqual(plan.representation(wanted), answer)
                changed = b'!' + original[1:]
                self.assertEqual(plan.representation(changed), (changed, None))

    async def test_unknown_company_bundle_passes_through_without_caching(self):
        source = b'window.__ModuleLoader__.load({\n  id: "@megmeet/dsh-company-ui",\n// new worker'
        query = "?" + assets.COMPANY_FILE + ",@employee/custom/client.js&rev=123456789abc"
        plan = assets.native_program_plan("GET", "/plugins/", query, {})
        validate = AsyncMock()
        result = await cloud.native_program_response(ScriptResponse(source), validate, plan,
                                                     dict(cloud.HEADERS), {"if-none-match": "*"})
        self.assertEqual(result.body, source)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertNotIn("etag", result.headers)
        validate.assert_awaited_once()

    async def test_conditional_download_revalidates_the_employee(self):
        source = b"known build"
        digest = hashlib.sha256(source).hexdigest()
        plan = {assets.COMPANY_FILE}
        with patch.dict(assets.PUBLIC_ASSETS, {assets.COMPANY_FILE: (len(source), digest)}):
            req = {"if-none-match": 'W/"'+digest+'"'}
            validate = AsyncMock()
            result = await cloud.native_program_response(ScriptResponse(source), validate, plan, dict(cloud.HEADERS), req)
            self.assertEqual(result.status_code, 304)
            validate.assert_awaited_once()
            expired = AsyncMock(side_effect=IAMFailure(401, "authentication_required"))
            with self.assertRaises(IAMFailure):
                await cloud.native_program_response(ScriptResponse(source), expired, plan, dict(cloud.HEADERS), req)

    async def test_verified_requests_share_compression_but_not_access(self):
        raw = b"known-module" * 1024
        pin = (len(raw), hashlib.sha256(raw).hexdigest())
        plan = {assets.COMPANY_FILE}

        async def request(check, headers=None):
            return await cloud.native_program_response(
                ScriptResponse(raw), check, plan, dict(cloud.HEADERS),
                headers or {"accept-encoding": "gzip"})

        with (patch.dict(assets.PUBLIC_ASSETS, {assets.COMPANY_FILE: pin}),
              patch.object(cloud, "_compressed_assets", cloud.OrderedDict()),
              patch.object(cloud, "_compress_asset", wraps=cloud._compress_asset) as encode):
            checks = [AsyncMock() for _ in range(8)]
            replies = await asyncio.gather(*(request(check) for check in checks))
            for reply, check in zip(replies, checks):
                self.assertGreaterEqual(check.await_count, 1)
                self.assertEqual(gzip.decompress(reply.body), raw)
                self.assertEqual(reply.headers["etag"], 'W/"' + pin[1] + '"')
                self.assertEqual(reply.headers["cache-control"], "private, no-cache, must-revalidate")
            with self.assertRaises(IAMFailure):
                await request(AsyncMock(side_effect=IAMFailure(401, "authentication_required")))
            for headers in ({"accept-encoding":"gzip;q=0"}, {"range":"bytes=0-5", "accept-encoding":"gzip"}):
                self.assertEqual((await request(AsyncMock(), headers)).body, raw)
            encode.assert_awaited_once()

    async def test_waiter_cancellation_does_not_cancel_shared_compression(self):
        started = asyncio.Event()
        resume = asyncio.Event()
        # Pin the exact join point, independent of thread-pool timing.
        both = asyncio.Event()
        original = asyncio.shield
        jobs = []

        def join(task):
            jobs.append(task)
            if len(jobs) == 2:
                both.set()
            return original(task)

        raw = b"coalesced test module"

        async def work(digest, body):
            started.set()
            await resume.wait()
            return gzip.compress(body)

        with (patch.object(cloud, "_asset_jobs", {}),
              patch.object(cloud, "_compressed_assets", cloud.OrderedDict()),
              patch.object(cloud, "_compress_asset", side_effect=work) as encode,
              patch.object(cloud.asyncio, "shield", side_effect=join)):
            first = asyncio.create_task(cloud._gzip_verified_asset(raw))
            await asyncio.wait_for(started.wait(), 10)
            second = asyncio.create_task(cloud._gzip_verified_asset(raw))
            await asyncio.wait_for(both.wait(), 10)
            self.assertIs(jobs[0], jobs[1])
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            self.assertFalse(next(iter(cloud._asset_jobs.values())).cancelled())
            resume.set()
            self.assertEqual(gzip.decompress(await second), raw)
            self.assertFalse(cloud._asset_jobs)
            encode.assert_awaited_once()

    async def test_failed_compression_does_not_poison_subsequent_attempts(self):
        raw = b"module with transient failure"
        with (patch.object(cloud, "_asset_jobs", {}),
              patch.object(cloud, "_compressed_assets", cloud.OrderedDict())):
            with patch.object(cloud, "_compress_asset", side_effect=ValueError("fixture")):
                with self.assertRaises(ValueError):
                    await cloud._gzip_verified_asset(raw)
            self.assertFalse(cloud._asset_jobs)
            self.assertFalse(cloud._compressed_assets)
            self.assertEqual(gzip.decompress(await cloud._gzip_verified_asset(raw)), raw)
