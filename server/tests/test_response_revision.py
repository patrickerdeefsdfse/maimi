"""A request or prompt cannot serve as evidence of an upstream model update."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from app import usage_producer as usage


class ReportedRevision(unittest.TestCase):
    def setUp(self):
        self.counts = dict.fromkeys(('1214', '1017', 'unspecified'), 0)
        scope = patch.object(usage, '_releases', self.counts)
        scope.start()
        self.addCleanup(scope.stop)
        self.sink = Mock()

    def stream(self, *lines, done=True):
        meter = usage.ModelMeter('fixture', self.sink)
        raw = ''.join('data: ' + line + '\n\n' for line in lines)
        if done:
            raw += 'data: [DONE]\n\n'
        for i in range(0, len(raw), 3):
            meter.feed(raw[i:i + 3].encode())
        meter.finish()
        meter.finish('succeeded')

    def test_streamed_success_counted_only_once(self):
        self.stream('{"model":"deepseek-v4.1-flash-1214","choices":[]}',
                    '{"model":"DeepSeek-V4.1-Flash-261214","choices":[]}')
        self.assertEqual(self.counts, {'1214': 1, '1017': 0, 'unspecified': 0})
        self.assertNotIn('1214', str(self.sink.submit.call_args.args[1].keys()))
        self.assertNotIn('model_id', self.sink.submit.call_args.args[1])
        self.assertNotIn('revision', self.sink.submit.call_args.args[1])

    def test_alias_untrusted_fields_and_conflicts(self):
        self.stream('{"model":"deepseek-flash","choices":[{"text":"deepseek-v4.1-flash-1214"}]}')
        self.stream('{"model":"deepseek-v4.1-flash-1214"}', '{"model":"deepseek-v4.1-flash-1017"}')
        self.stream('{"model":"private-alias"}')
        self.assertEqual(self.counts['unspecified'], 3)
        self.assertNotIn('private-alias', str(usage.release_lines()))

    def test_errors_and_interrupted_stream_excluded(self):
        self.stream('{"model":"deepseek-v4.1-flash-1214"}', done=False)
        self.stream('{"model":"deepseek-v4.1-flash-1214","error":{"code":1}}')
        self.assertEqual(sum(self.counts.values()), 0)

    def test_one_shot_preserves_billing_data(self):
        meter = usage.ModelMeter('fixture', self.sink)
        meter.observe_response('deepseek-v4.1-flash-20261017')
        meter.finish('succeeded', {'completion_tokens': 3})
        self.assertEqual(self.sink.submit.call_args.args[1]['output_tokens'], 3)
        self.assertIn('maimi_model_responses_total{revision="1017"} 1', usage.release_lines())
        self.assertEqual(sum(self.counts.values()), 1)
