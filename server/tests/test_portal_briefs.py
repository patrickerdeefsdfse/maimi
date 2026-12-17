import json
import unittest

from app import cosmic_entry as home


class Briefs(unittest.TestCase):
    def test_public_digest_has_seven_local_entries(self):
        html = home.LANDING_HTML
        self.assertEqual(html.count('<details class="brief"'), 7)
        self.assertEqual(html.count('<summary class="story"'), 3)
        self.assertEqual(html.count('<summary class="model"'), 4)
        self.assertEqual(html.count('查看官方原文（外网）'), 7)
        self.assertNotIn('/v1/connectors/ew/credentials', html)
        self.assertNotIn('{{news', html)
        self.assertNotIn('{{model', html)
        self.assertIn('id="mine-tab"', html)
        self.assertIn('{{knowledgeLink}}', html)

    def setUp(self):
        self.text = '{{news1.title}} {{news1.stamp}} {{news1.source}} {{news2.title}}'
        self.row = dict(label='厂商', title='A <test> & B', summary='摘要', date='2026-02-02',
                        source='https://openai.com/index/news/')

    def test_overrides_are_escaped_and_scoped(self):
        value = home.render_briefs(self.text, json.dumps({'news1': self.row}))
        self.assertEqual(value, 'A &lt;test&gt; &amp; B 2026.02.02 https://openai.com/index/news/ ' + home._BRIEFS['news2'][2])

    def test_untrusted_or_partial_updates_retain_last_packaged_edition(self):
        defaults = home.render_briefs(self.text)
        for entry in [{'source': s} for s in ('http://openai.com/', 'javascript:alert(1)',
                                                'https://openai.com@evil.invalid/', 'https://openai.com/a?key=value',
                                                'https://openai.com.evil.invalid/', 'https://openai.com/../x')] + [
                {'title':'{{knowledgeLink}}'}, {'date':'2025-02-29'}, {'summary': 3}, {'summary':'x'*281}]:
            self.assertEqual(home.render_briefs(self.text, json.dumps(
                {'news1': self.row, 'model1': self.row | entry})), defaults)
        for broken in ('[', '1', '{"news1":{}}', '{"invalid":1}', 'a'*17000):
            self.assertEqual(home.render_briefs(self.text, broken), defaults)
