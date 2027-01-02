"""Regression tests for the RC4 and RC5 workspace loaders, using only local bytes."""
import hashlib
import json
import os
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from app import native_program_assets as assets
from app import personal_cloud as cloud
from app.iam_oauth import IAMFailure


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Program:
    status_code = 200
    headers = {'content-type': 'text/javascript; charset=utf-8'}

    def __init__(self, data):
        self.data = data

    async def aiter_raw(self):
        yield self.data[:31]
        yield self.data[31:]


class WorkspacePrograms(IsolatedAsyncioTestCase):
    async def test_retained_host_ui_is_pinned_and_revalidated(self):
        ui = assets._company_ui()
        self.assertEqual((len(ui), digest(ui)), assets.BAKED_COMPANY)
        original = b'previous company module'
        plan = assets.native_program_plan('GET', '/plugins/' + assets.COMPANY_FILE, 'rev=abcdef123456', {})
        tag = 'W/"' + digest(original) + '"'
        with patch.object(assets, 'RC4_COMPANY', (len(original), digest(original))):
            validate = AsyncMock()
            result = await cloud.native_program_response(Program(original), validate, plan,
                    dict(cloud.HEADERS), {'if-none-match':tag})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.body, ui)
            validate.assert_awaited_once()
            cached = await cloud.native_program_response(Program(original), validate, plan,
                    dict(cloud.HEADERS), {'if-none-match':result.headers['etag']})
            self.assertEqual(cached.status_code, 304)
            self.assertEqual(validate.await_count, 2)
            with patch.object(assets, '_company_ui', return_value=None):
                self.assertEqual(await assets.read_native_program(Program(original), validate, plan), (original, tag))
            stale = AsyncMock(side_effect=IAMFailure(401, 'authentication_required'))
            with self.assertRaises(IAMFailure):
                await cloud.native_program_response(Program(original), stale, plan, dict(cloud.HEADERS),
                        {'if-none-match':result.headers['etag']})

    def test_batch_requires_verified_input_output_and_trailer(self):
        ui = assets._company_ui()
        old = b'unchanged preceding module;\nprevious UI;\nother module;\n'
        new = old.replace(b'previous UI', ui)
        a, b = (len(old), digest(old)), (len(new), digest(new))
        tail = b'//# sourceMappingURL=example\n'
        plan = assets.ProgramBatch(frozenset((a, b)), tail)
        with patch.object(assets, 'RC4_COMPANY', (11, digest(b'previous UI'))), \
                patch.object(assets, '_COMPANY_ROLLOVER', {a: (old.index(b'previous UI'), b, (11, digest(b'previous UI')))}):
            self.assertEqual(plan.representation(old + tail), (new + tail, plan.etag(new + tail)))
            for data in (b'!' + old[1:] + tail, old + tail[:-1], old + b'!' + tail):
                self.assertEqual(plan.representation(data), (data, None))
            with patch.object(assets, '_company_ui', return_value=b'!' + ui[1:]):
                self.assertEqual(plan.representation(old + tail), (old + tail, plan.etag(old + tail)))
            only_prior = assets.ProgramBatch(frozenset((a,)), tail)
            self.assertEqual(only_prior.representation(old + tail), (old + tail, plan.etag(old + tail)))

    def test_pins_match_both_ordered_loaders(self):
        table = json.loads(Path(assets.__file__).with_name('native-batches.json').read_bytes())
        old, new = (table['0.3.0-rc.' + v] for v in ('4', '5'))
        self.assertEqual(len(old), 3)
        self.assertEqual(set(old), set(new))
        for key in old:
            self.assertIn(tuple(old[key]), assets.BATCHES[key])
            self.assertIn(tuple(new[key]), assets.BATCHES[key])
        self.assertEqual(sum(old[k] != new[k] for k in old), 2)
        for module in (assets.COMPANY_FILE, assets.SETTINGS_FILE):
            query = '?' + module + '&rev=123456789abc'
            plan = assets.native_program_plan('GET', '/plugins/', query, {})
            self.assertIsInstance(plan, assets.ProgramBatch)
            self.assertEqual(len(plan.pins), 8 if module == assets.COMPANY_FILE else 2)
            self.assertEqual(plan.trailer, ('//# sourceMappingURL=??' + module + '.map&rev=123456789abc\n').encode())
        current = assets._company_ui()
        self.assertIn((len(current)+2, digest(current+b';\n')), assets.SINGLE_SEGMENTS[assets.COMPANY_FILE])
        self.assertTrue(any({assets._RC4_FIRST, assets._RC5_FIRST, assets._WEB170_FIRST,
                             assets._WEB171_FIRST, assets._WEB187_FIRST, assets._WEB195_FIRST,
                             assets._WEB201_FIRST, assets._WEB_FIRST} <= pins
                            for pins in assets.BATCHES.values()))
        for source in (assets._RC4_FIRST, assets._RC5_FIRST, assets._WEB170_FIRST,
                       assets._WEB171_FIRST, assets._WEB187_FIRST, assets._WEB195_FIRST, assets._WEB201_FIRST):
            offset, target, pin = assets._COMPANY_ROLLOVER[source]
            self.assertEqual((offset, target), (850240, assets._WEB_FIRST))
            self.assertEqual(target[0], source[0] - pin[0] + len(current))

    def test_retained_rc402_uses_the_correct_client_offset(self):
        for source, expected in ((assets._RC402_WEB195_FIRST, assets.WEB195_COMPANY),
                                 (assets._RC402_WEB201_FIRST, assets.WEB201_COMPANY)):
            offset, target, pin = assets._COMPANY_ROLLOVER[source]
            self.assertEqual((offset, target, pin), (959267, assets._RC402_WEB_FIRST, expected))
            self.assertEqual(target[0], source[0] - pin[0] + len(assets._company_ui()))
            self.assertTrue(any({source, target} <= pins for pins in assets.BATCHES.values()))

    async def test_unknown_single_program_is_not_cacheable_and_auth_is_rechecked(self):
        query = '?' + assets.COMPANY_FILE + '&rev=123456789abc'
        plan = assets.native_program_plan('GET', '/plugins/', query, {})
        data = b'new unpinned program;\n' + plan.trailer
        validate = AsyncMock()
        result = await cloud.native_program_response(Program(data), validate, plan, dict(cloud.HEADERS),
                                                     {'if-none-match': '*'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers['cache-control'], 'no-store')
        self.assertNotIn('etag', result.headers)
        self.assertEqual(result.body, data)
        validate.assert_awaited_once()
        expired = AsyncMock(side_effect=IAMFailure(401, 'authentication_required'))
        with self.assertRaises(IAMFailure):
            await cloud.native_program_response(Program(data), expired, plan, dict(cloud.HEADERS),
                                                {'if-none-match': '*'})

    async def replay(self, body, plan, previous_tag=None, expected=None):
        expected = body if expected is None else expected
        tag = 'W/"' + digest(expected) + '"'
        validate = AsyncMock()
        headers = {'if-none-match': previous_tag} if previous_tag else {}
        result = await cloud.native_program_response(Program(body), validate, plan, dict(cloud.HEADERS), headers)
        self.assertEqual(result.status_code, 304 if tag == previous_tag else 200)
        self.assertEqual(result.headers['etag'], tag)
        self.assertEqual(result.headers['cache-control'], 'private, no-cache, must-revalidate')
        self.assertEqual(result.body, b'' if previous_tag == tag else expected)
        cached = await cloud.native_program_response(Program(body), validate, plan, dict(cloud.HEADERS),
                                                     {'if-none-match': tag})
        self.assertEqual(cached.status_code, 304)
        self.assertEqual(validate.await_count, 2)
        return tag

    if os.environ.get('MAIMI_WORKSPACE_RC4') and os.environ.get('MAIMI_WORKSPACE_RC5'):
        async def test_real_captures_switch_in_both_directions(self):
            # Reuse the same valid revision for both images. A new response
            # must be sent whenever bytes differ, even if metadata is reused.
            from build_native_batches import build
            from app.personal_cloud_static import ASSETS
            table = json.loads(Path(assets.__file__).with_name('native-batches.json').read_bytes())
            seen = {}
            for version in ('4', '5', '4'):
                folder = Path(os.environ['MAIMI_WORKSPACE_RC' + version])
                meta = json.loads((folder / 'results.json').read_bytes())
                self.assertEqual(build(folder), table['0.3.0-rc.' + version])
                self.assertEqual(len(meta['segments']), 85)
                for path, entry in meta['endpoints'].items():
                    if path.startswith('assets/'):
                        self.assertEqual(ASSETS['/' + path], (entry['bytes'], entry['sha256'],
                                                              entry['mime'].split(';')[0]))
                for row in meta['batches']:
                    blob = (folder / (row['sha256'] + '.js')).read_bytes()
                    plan = assets.native_program_plan('GET', '/plugins/', row['query'], {})
                    self.assertEqual(plan.etag(blob), 'W/"' + row['sha256'] + '"')
                    self.assertIsNone(plan.etag(blob + b'\n'))
                    self.assertIsNone(plan.etag(b'!' + blob[1:]))
                    key = row['query'].split('&rev=')[0]
                    stable = assets.native_program_plan('GET', '/plugins/', key + '&rev=abcdef123456', {})
                    data = blob[:-len(plan.trailer)] + stable.trailer
                    prior_segments = []
                    pos = 0
                    for name in key[1:].split(','):
                        size, checksum = meta['segments'][name.removesuffix('/client.js')]
                        piece = blob[pos:pos + size]
                        pos += size
                        self.assertEqual(digest(piece), checksum)
                        expected = (assets._company_ui() + b';\n') if name == assets.COMPANY_FILE else piece
                        prior_segments.append(expected)
                        if name not in (assets.COMPANY_FILE, assets.SETTINGS_FILE):
                            continue
                        one = assets.native_program_plan('GET', '/plugins/', '?' + name + '&rev=abcdef123456', {})
                        seen[name] = await self.replay(piece + one.trailer, one, seen.get(name), expected + one.trailer)
                        if name == assets.COMPANY_FILE:
                            self.assertTrue(piece.endswith(b';\n'))
                            direct = assets.native_program_plan('GET', '/plugins/' + name, 'rev=abcdef123456', {})
                            seen['direct'] = await self.replay(piece[:-2], direct, seen.get('direct'), expected[:-2])
                    output = b''.join(prior_segments) + stable.trailer
                    self.assertEqual(stable.representation(data)[0], output)
                    seen[key] = await self.replay(data, stable, seen.get(key), output)
            self.assertEqual(len(seen), 6)
