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
