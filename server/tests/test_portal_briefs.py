import json
import unittest

from app import cosmic_entry as home


class Briefs(unittest.TestCase):
    def test_public_digest_contains_only_employee_updates_and_guidance(self):
        html = home.LANDING_HTML
        self.assertEqual(html.count('<summary class="story"'), 3)
        self.assertIn('麦米动态', html)
        self.assertIn('我的模型', html)
        self.assertIn('环境自检', html)
        self.assertIn('常见问题', html)
        self.assertIn('查看最新版本和文件大小', html)
        self.assertNotIn('查看官方原文', html)
        self.assertNotIn('href="https://', html)
        for row in home._BRIEFS.values():
            self.assertNotIn(row[2], html)
            self.assertNotIn(row[-1], html)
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
