"""Exercise the home download link independently of production artwork and storage."""
import os
import unittest
from html.parser import HTMLParser
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from starlette.requests import Request
from app import cosmos_assets

with patch.object(cosmos_assets, 'load_assets', return_value={}):
    from app import production_landing as landing


class DownloadLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        link = dict(attrs)
        if tag == 'a' and link.get('class') == 'primary':
            self.links.append(link)


class WindowsDownload(unittest.TestCase):
    version = '1.2.3'
    share = 'https://alidocs.dingtalk.com/share/test-only?x=one&y=two'

    def render(self, version, url):
        config = dict(MAIMI_DEPLOYMENT_MODE='production-ha', MAIMI_WINDOWS_INSTALLER_SHARE_URL='', MAIMI_WINDOWS_DOWNLOAD_SHARE_VERSION=version, MAIMI_WINDOWS_DOWNLOAD_SHARE_URL=url)
        with patch.dict(os.environ, config), patch.object(landing, 'current_release', return_value=(self.version, 'Maimi.exe', 128)):
            html = landing.download(Request({'type':'http','method':'GET'})).body.decode()
        links = DownloadLinks()
        links.feed(html)
        return links.links[0], html

    def test_internal_fallback(self):
        for version, url in [
            ('', ''), ('', self.share), ('1.2.2', self.share),
            (self.version, 'http://alidocs.dingtalk.com/test'),
            (self.version, 'https://dingtalk.com.example.invalid/test'),
            (self.version, 'https://outside.invalid@alidocs.dingtalk.com/test'),
            (self.version, 'https://alidocs.dingtalk.com:8443/test'),
            (self.version, 'https://[invalid/test'),
        ]:
            with self.subTest(url=url, version=version):
                link, _ = self.render(version, url)
                self.assertEqual(link['href'], landing.PREFIX + 'Maimi.exe')
                self.assertIn('download', link)
                self.assertNotIn('target', link)

    def test_share_matches_published_installer(self):
        link, html = self.render(self.version, self.share)
        self.assertEqual(link['href'], self.share)
        self.assertIn('<dt>钉钉文件版本</dt><dd>1.2.3</dd>', html)
        self.assertNotIn('未核实', html)
        self.assertIn('&amp;y=two', html)
        self.assertEqual(link['target'], '_blank')
        self.assertEqual(set(link['rel'].split()), {'noopener', 'noreferrer'})
        self.assertNotIn('download', link)

    def test_standing_company_file_in_navigation_is_independent_of_update_feed(self):
        with patch.dict(os.environ, {'MAIMI_DEPLOYMENT_MODE':'production-ha','MAIMI_WINDOWS_INSTALLER_SHARE_URL': self.share,'MAIMI_WINDOWS_DOWNLOAD_SHARE_VERSION':''}), patch.object(landing, 'current_release') as feed:
            info = landing.installer_info()
        feed.assert_not_called()
        self.assertEqual(info, dict(url=self.share, version=None, bytes=None, shared=True))

    def company_download(self, attested='', url=None, current='2.3.4'):
        config = dict(MAIMI_DEPLOYMENT_MODE='production-ha', MAIMI_WINDOWS_INSTALLER_SHARE_URL=self.share,
                      MAIMI_WINDOWS_DOWNLOAD_SHARE_VERSION=attested, MAIMI_WINDOWS_DOWNLOAD_SHARE_URL=url or self.share)
        release = (current, 'Maimi.exe', 8 * 1024**2) if current else None
        with patch.dict(os.environ, config), patch.object(landing, 'current_release', return_value=release) as feed:
            get = landing.download(Request({'type':'http','method':'GET'}))
            feed.assert_called_once_with()
            head = landing.download(Request({'type':'http','method':'HEAD'}))
        self.assertFalse(head.body)
        self.assertEqual(int(head.headers['content-length']), len(get.body))
        self.assertEqual(get.headers['cache-control'], 'no-store')
        self.assertIn("style-src 'self'", get.headers['content-security-policy'])
        html = get.body.decode()
        links = DownloadLinks()
        links.feed(html)
        self.assertEqual(len(links.links), 1)
        self.assertEqual(links.links[0]['href'], self.share)
        self.assertIn('Windows x64 · 钉钉网盘', html)
        self.assertNotIn(landing.PREFIX, html)
        self.assertNotIn('MAIMI_WINDOWS_', html)
        self.assertNotIn('最新版', html)
        return html

    def test_company_file_reference_is_not_a_claim_about_dingtalk(self):
        other = 'https://alidocs.dingtalk.com/share/other'
        for attested, url in [('', self.share), ('2.3.4', other), ('<invalid>', self.share)]:
            with self.subTest(attested=attested, url=url):
                html = self.company_download(attested, url)
                self.assertIn('<dt>钉钉文件版本</dt><dd>未核实</dd>', html)
                self.assertIn('<dt>公司更新源版本</dt><dd>2.3.4</dd>', html)
                self.assertNotIn('MiB', html)
                self.assertNotIn('invalid', html)
                self.assertNotIn(other, html)
                self.assertIn('产品版本', html)
                self.assertIn('管理员', html)
                self.assertLess(html.index('安装前核对版本'), html.index('下载安装包'))

    def test_company_file_still_visible_if_release_missing(self):
        for attested in ('', self.version):
            html = self.company_download(attested, current=None)
            self.assertIn('<dt>钉钉文件版本</dt><dd>' + (attested or '未核实') + '</dd>', html)
            self.assertIn('<dt>公司更新源版本</dt><dd>暂时无法获取</dd>', html)
            self.assertIn('管理员', html)

    def test_publisher_confirmed_file_may_differ_from_release(self):
        html = self.company_download(self.version)
        self.assertIn('<dt>钉钉文件版本</dt><dd>1.2.3</dd>', html)
        self.assertIn('<dt>公司更新源版本</dt><dd>2.3.4</dd>', html)
        self.assertIn('版本不同', html)
        self.assertNotIn('MiB', html)
        html = self.company_download(self.version, current=self.version)
        self.assertIn('<dt>钉钉文件版本</dt><dd>1.2.3</dd>', html)
        self.assertIn('<dt>文件大小</dt><dd>8.0 MiB</dd>', html)
        self.assertNotIn('未核实', html)
        self.assertNotIn('版本不同', html)


if __name__ == '__main__':
    unittest.main()
