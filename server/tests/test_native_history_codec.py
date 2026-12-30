"""PostgreSQL history wire and replay compatibility. Only synthetic records."""
from copy import deepcopy
import json
from random import Random
from unittest import TestCase

from app import native_history as history


class NativeHistoryCodec(TestCase):
    def round_trip(self, record):
        original = deepcopy(record)
        stored = history._pack(record)
        # Simulate JSONB key ordering. No unsupported code unit may reach PG.
        wire = json.dumps(stored, ensure_ascii=False, allow_nan=False, sort_keys=True)
        wire.encode('utf8')
        self.assertNotIn('\0', wire)
        self.assertNotIn(r'\u0000', wire.replace('\\\\', ''))
        saved = json.loads(wire)
        self.assertEqual(history._unpack(saved), original)
        self.assertEqual(history._pack(history._unpack(saved)), saved)
        self.assertEqual(record, original)
        self.assertEqual(history._pack(record), saved)
        self.assertEqual(json.loads(history._response(original).body), original)
        return saved

    def test_ordinary_history_is_unchanged(self):
        record = {'seq': 0, 'type': 'tool/result',
                  'data': ['中文🙂', r'\u0000', '␀0', '␀d800', '\n\t\b', '�', 3, True, None]}
        self.assertIs(history._pack(record), record)
        self.assertIs(history._unpack(record), record)
        self.assertEqual(self.round_trip(record), record)

    def test_tool_round_trip_and_sql_attachment_lookup(self):
        ref = {'attachmentId': 'sha256:'+'a'*64, 'bytes': 300, 'mediaType': 'image/png'}
        record = {'seq': 12, 'type': 'tool/result', 'time': 1700000000123,
                  'data': {'result': ['abc\0\0def', r'file\u0000', '␀0', '␀d800', ref]}}
        stored = self.round_trip(record)
        self.assertEqual(stored['data']['result'][-1], ref)
        for key in ('seq', 'type', 'time'):
            self.assertEqual(stored[key], record[key])
        self.assertIn(history._CODEC, stored)

    def test_different_inputs_do_not_collapse(self):
        values = ('\0', '␀0', '␀', r'\u0000', '�', '\ud800', '␀d800', '␀␀0')
        stored = [self.round_trip({'data': {s: s, 'nested': ['\0', s]}}) for s in values]
        self.assertEqual(len(set(json.dumps(x) for x in stored)), len(values))

    def test_duplicate_looking_keys_and_marker_preserved(self):
        for field in (None, True, {}, [], ['x'], [None], '\0', {'\0':'␀0'}):
            self.round_trip({history._CODEC: field, '\0':'a', '␀0':'b', r'\u0000':'c',
                             'data': {history._CODEC: [], '\udfff': None, '␀dfff': False}})
            self.round_trip({history._CODEC: field})

    def test_header_metadata_and_projection(self):
        title = '测\0试\udfff' + '字'*600
        header = {'id':'s','version':4,'title': title}
        row = dict(header=self.round_trip(header), event_count=8, inherited_event_count=0, revision=3)
        self.assertEqual(history.metadata(row)['header'], header)
        self.assertEqual(history._title(title), '测␀试�'+'字'*496)
        self.assertEqual(history._title('内容🙂'), '内容🙂')

    def test_supplementary_and_isolated_code_units(self):
        self.round_trip({'text': ['\ud800', '\udbff', '\udc00', '\udfff', '😀', '␀dfff']})
        self.round_trip(json.loads(r'{"emoji":"\ud83d\ude01","content":"\u0000"}'))
        response = history._response({'a':'x\ud800y'})
        self.assertEqual(response.media_type, 'application/json')
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(response.headers['pragma'], 'no-cache')

    def test_mixed_strings(self):
        rand = Random(17)
        for _ in range(90):
            text = ''.join(rand.choices('x中0😀␀\\\0\ud800\udfff\td8abf', k=90))
            record = json.loads(json.dumps({'data':[text, {text: 'ok'}]}))
            self.round_trip(record)

    def test_invalid_numbers_rejected_before_pg(self):
        for string in ('NaN', 'Infinity', '-Infinity', '1e999'):
            with self.assertRaises(ValueError):
                json.loads(string, parse_float=history._finite, parse_constant=history._finite)
        self.assertEqual(history._finite('1.125'), 1.125)
