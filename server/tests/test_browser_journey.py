"""Single foreground heartbeat, bounded timings, no identity in metric labels."""
import unittest
from unittest.mock import patch

from starlette.datastructures import Headers

from app import browser_timings as metrics


class PortalJourney(unittest.TestCase):
    def observe(self, samples, source='workspace'):
        old = 'x-maimi-editor-ms' if source == 'iam' else 'x-maimi-workspace-editor-ms'
        headers = Headers(raw=[(old.encode(), b'520')] +
                          [(b'x-maimi-entry-phases', value.encode()) for value in samples])
        with patch.object(metrics, 'observe') as record:
            metrics.observe_presence(headers)
        record.assert_called_once()
        args, kwargs = record.call_args
        return {kwargs['source']: args[0], **{k: str(v) for k, v in kwargs.get('phases', ())}}

    def test_timings_are_finite_and_do_not_replace_existing_samples(self):
        self.assertEqual(self.observe(['v1,cold,103,813,990']), {
            'workspace': '520', 'cold_draft': '103', 'cold_open': '813', 'cold_ready': '990'})
        self.assertEqual(self.observe(['v1,resume,-,1,8']), {
            'workspace': '520', 'resume_open': '1', 'resume_ready': '8'})
        self.assertEqual(self.observe(['v1,iam,200,600000,-'], 'iam'), {
            'iam': '520', 'iam_draft': '200', 'iam_open': '600000'})
        self.assertIn('maimi_browser_portal_cold_to_ready_milliseconds_count ', '\n'.join(metrics.lines()))

    def test_charges_one_credit_and_rejects_invalid_parent(self):
        def count(key):
            return metrics._counts[key][-1]
        with patch.object(metrics, '_tokens', 1), patch.object(metrics, '_last', 0), \
                patch.object(metrics, 'monotonic', return_value=0), \
                patch.object(metrics, '_counts', {k: [0] * len(v) for k, v in metrics._counts.items()}), \
                patch.object(metrics, '_sums', dict.fromkeys(metrics._sums, 0)):
            for value in ('600001', '10', '20'):
                metrics.observe_presence(Headers({'x-maimi-workspace-editor-ms': value,
                                                  'x-maimi-entry-phases': 'v1,cold,2,3,8'}))
            self.assertEqual([count(k) for k in ('workspace', 'cold_draft', 'cold_open', 'cold_ready')], [1]*4)
            self.assertEqual(metrics._sums['workspace'], 10)

    def test_malformed_or_duplicate_does_not_change_legacy_counter(self):
        valid = 'v1,cold,2,30,55'
        for items in ([], [valid, valid], ['v1,cold,03,40,66'], ['v1,unknown,1,2,3'],
                      ['v1,resume,2,1,44'], ['v1,iam,1,2,3'], ['v1,cold,-,22,1'],
                      ['v1,cold,1,2,600001'], ['v1,resume,2,3,4,5'], ['0' * 1000]):
            self.assertEqual(self.observe(items), {'workspace': '520'})
        with patch.object(metrics, 'observe') as record:
            metrics.observe_presence(Headers({'x-maimi-entry-phases': valid}))
            record.assert_not_called()
