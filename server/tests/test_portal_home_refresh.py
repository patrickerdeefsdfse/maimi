"""Public pages keep their navigation, no-script fallbacks and fixed content policies."""
import base64
import hashlib
import os
import re
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from app import cosmic_entry, production_landing, web_login_entry


class Tags(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.elements = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def find(self, tag):
        return [attrs for name, attrs in self.elements if name == tag]


class PortalRefresh(unittest.TestCase):
    def test_default_is_dark_green_even_without_script_or_on_a_light_system(self):
        html = cosmic_entry.LANDING_HTML
        tags = Tags(html)
        metadata = {item.get('name'): item.get('content') for item in tags.find('meta')}
        self.assertEqual(metadata['color-scheme'], 'dark')
        self.assertEqual(metadata['theme-color'], '#07110e')
        css = cosmic_entry.ASSETS[cosmic_entry.HOME_URLS['home.css']][0].decode()
        script = cosmic_entry.ASSETS[cosmic_entry.HOME_URLS['home.js']][0].decode()
        primary = re.search(r':root\s*\{([^}]*)\}', css)[1]
        self.assertIn('color-scheme:dark', primary)
        self.assertIn('--page:#07110e', primary)
        self.assertNotIn('prefers-color-scheme', css + script)
        self.assertNotIn('#ff8846', html)
        self.assertNotIn('#ec7e26', css)

    def test_home_has_only_dark_green_and_opt_in_white_backgrounds(self):
        tags = Tags(cosmic_entry.LANDING_HTML)
        theme, = (button for button in tags.find('button') if button.get('id') == 'theme')
        self.assertEqual(theme['aria-label'], '切换至白色背景')
        self.assertEqual(theme['title'], theme['aria-label'])
        css = cosmic_entry.ASSETS[cosmic_entry.HOME_URLS['home.css']][0].decode()
        script = cosmic_entry.ASSETS[cosmic_entry.HOME_URLS['home.js']][0].decode()
        white = re.search(r':root\[data-theme=light\]\s*\{([^}]*)\}', css)[1]
        self.assertIn('color-scheme:light', white)
        self.assertIn('--page:#fff;', white)
        self.assertNotIn('forest', css + script)
        self.assertIn('切换至黑绿背景', script)
        self.assertIn('maimi.portal.background.v1', script)
        self.assertIn('localStorage.getItem(themeKey)', script)
        self.assertEqual(script.count('localStorage.setItem('), 1)
        self.assertGreater(script.index('localStorage.setItem('), script.index('theme.addEventListener("click"'))

    def test_title_shares_the_app_icon_with_browser_and_touch_shortcuts(self):
        html = cosmic_entry.LANDING_HTML
        icon = cosmic_entry.HOME_URLS['maimi-icon.png']
        data, mime = cosmic_entry.ASSETS[icon]
        self.assertEqual(mime, 'image/png')
        self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertIn(hashlib.sha256(data).hexdigest()[:20], icon)
        self.assertLess(len(data), 32 * 1024)
        title, = re.findall(r'<h1\b[^>]*>(.*?)</h1>', html, flags=re.S)
        image, = Tags(title).find('img')
        self.assertEqual((image['src'], image['alt']), (icon, ''))
        self.assertEqual(re.sub(r'<[^>]+>', '', title).strip(), '麦米办公助手')
        links = {item.get('rel'): item.get('href') for item in Tags(html).find('link')}
        self.assertEqual(links['icon'], icon)
        self.assertEqual(links['apple-touch-icon'], icon)

    def test_entry_routes_are_static_and_assets_are_local(self):
        html = cosmic_entry.LANDING_HTML
        tags = Tags(html)
        ids = [attrs['id'] for _, attrs in tags.elements if 'id' in attrs]
        self.assertEqual(len(ids), len(set(ids)))
        links = {a.get('href') for a in tags.find('a')}
        self.assertTrue({'/maimi/web/', '/maimi/download',
                         '/maimi/admin/?view=skills',
                         '/maimi/download?view=guide', '/maimi/download?view=check'} <= links)
        for anchor in links:
            if anchor and anchor.startswith('#'):
                self.assertIn(anchor[1:], ids)
        self.assertIn('{{knowledgeLink}}', html)
        self.assertNotIn('/v1/personal-model/', html)
        self.assertNotIn('/v1/personal-cloud/', html)
        self.assertTrue({'theme', 'menu', 'mine-tab', 'help', 'privacy', 'model-note'} <= set(ids))
        self.assertFalse({'motion', 'recent-tab', 'orbit', 'space'} & set(ids))
        self.assertFalse({'/maimi/admin/', '/maimi/admin/?view=monitor'} & links)
        self.assertNotIn('管理后台', html)
        self.assertNotIn('运行看板', html)
        self.assertIn('代理设置', html)
        self.assertIn('Windows x64', html)
        self.assertNotRegex(html, r'0\.15\.\d+')
        for button in tags.find('button'):
            if 'aria-controls' in button:
                self.assertIn(button['aria-controls'], ids)

    def test_starship_is_loaded_without_background_photography_or_video(self):
        tags = Tags(cosmic_entry.LANDING_HTML)
        urls = cosmic_entry.HOME_URLS
        preload = [item['href'] for item in tags.find('link') if item.get('rel') == 'preload']
        self.assertEqual(preload, [urls['voyage-ship.webp']])
        self.assertIn(urls['voyage-ship.webp'], {item.get('href') for item in tags.find('image')})
        data, mime = cosmic_entry.ASSETS[preload[0]]
        self.assertEqual((mime, data[:4], data[8:12]), ('image/webp', b'RIFF', b'WEBP'))
        self.assertLess(len(data), 768 * 1024)
        self.assertNotIn(urls['home-voyage.png'], cosmic_entry.LANDING_HTML)
        self.assertIn(urls['home-brand.svg'], {item.get('src') for item in tags.find('img')})
        self.assertFalse(any('data-src' in item for item in tags.find('button')))
        self.assertFalse(tags.find('video'))
        self.assertFalse(tags.find('canvas'))
        for asset in ('home-1.webp', 'home-2.webp', 'home-3.webp', 'home-orbit.mp4'):
            self.assertNotIn(urls[asset], cosmic_entry.LANDING_HTML)
        script = cosmic_entry.ASSETS[urls['home.js']][0].decode()
        self.assertNotIn('video.play', script)

    def test_entry_search_uses_only_existing_public_routes(self):
        source, picker = cosmic_entry.LANDING_HTML.split('<dialog id="finder"', 1)
        self.assertEqual(source.count('{{knowledgeLink}}'), 1)
        self.assertEqual(picker.count('{{knowledgeLink}}'), 1)
        self.assertIn('{{knowledgeDescription}}', picker)
        for term in ('查资料', '找资料', 'EW知识库'):
            self.assertIn(term, picker)
        source = source.replace('{{knowledgeLink}}', 'href="https://knowledge.invalid"')
        picker = picker.replace('{{knowledgeLink}}', 'href="https://knowledge.invalid"')
        targets = {a['href'] for a in Tags(source).find('a') if 'href' in a}
        for link in Tags('<dialog ' + picker).find('a'):
            destination = link['href']
            self.assertTrue(destination in targets or destination == '#help')
            self.assertIn('data-keywords', link)
        self.assertNotIn('<form', picker)
        self.assertIn('aria-controls="finder"', source)
        script = cosmic_entry.ASSETS[cosmic_entry.HOME_URLS['home.js']][0].decode()
        pick = script.split('const finder = ', 1)[1].split('function syncNavigation', 1)[0]
        self.assertIn('finder.showModal()', pick)
        self.assertNotRegex(pick, r'fetch\(|Storage|innerHTML')

    def test_phone_offers_copy_of_public_install_page_only(self):
        html = cosmic_entry.LANDING_HTML
        script = cosmic_entry.ASSETS[cosmic_entry.HOME_URLS['home.js']][0].decode()
        tags = Tags(html)
        copy, = (item for item in tags.find('button') if item.get('id') == 'copy-install')
        self.assertIn('hidden', copy)
        manual, = (item for item in tags.find('input') if item.get('id') == 'install-url')
        self.assertTrue({'readonly', 'hidden'} <= manual.keys())
        self.assertIn('new URL("/maimi/download", location.origin).href', script)
        self.assertIn('navigator.clipboard.writeText(installUrl)', script)
        self.assertNotIn('readText(', script)
        self.assertIn('manual.select()', script)

    def test_model_list_is_opt_in_and_does_not_persist_grants(self):
        tags = Tags(cosmic_entry.LANDING_HTML)
        button, = (item for item in tags.find('button') if item.get('id') == 'mine-tab')
        self.assertIn('hidden', button)
        self.assertEqual(button['aria-controls'], 'mine')
        self.assertEqual(button['aria-expanded'], 'false')
        script = cosmic_entry.ASSETS[cosmic_entry.HOME_URLS['home.js']][0].decode()
        self.assertIn('cache:"no-store"', script)
        self.assertIn('credentials:"same-origin"', script)
        self.assertIn('redirect:"error"', script)
        self.assertIn('addEventListener("pagehide", closeModels)', script)
        self.assertIn('if (document.hidden) closeModels()', script)
        self.assertNotIn('innerHTML', script)
        self.assertEqual(script.count('sessionStorage'), 1)
        self.assertIn('sessionStorage.setItem("maimi.portal.click.v1", String(Math.round(performance.timeOrigin + performance.now())))', script)
        self.assertNotIn("sessionStorage", script[script.index("function loadModels"):])
        self.assertNotIn('/web/navigation', script)
        self.assertEqual(script.count('fetch('), 1)

    def check_policy(self, response):
        policy = response.headers['content-security-policy']
        html = response.body.decode()
        self.assertNotIn('unsafe-inline', policy)
        self.assertIn("default-src 'none'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertIn('color-scheme:dark', html)
        self.assertIn('#07110e', html)
        self.assertIn(':focus-visible', html)
        for tag in ['style', 'script']:
            for text in re.findall(f'<{tag}>(.*?)</{tag}>', html, flags=re.S):
                encoded = base64.b64encode(hashlib.sha256(text.encode()).digest()).decode('ascii')
                self.assertIn("'sha256-" + encoded + "'", policy)
        return html

    def test_download_has_standard_user_guidance_and_retains_shared_stylesheet(self):
        settings = {'MAIMI_DEPLOYMENT_MODE': 'production-ha', 'MAIMI_WINDOWS_INSTALLER_SHARE_URL': '',
                    'MAIMI_WINDOWS_DOWNLOAD_SHARE_URL': ''}
        req = Request({'type': 'http', 'method': 'GET'})
        with patch.dict(os.environ, settings), patch.object(production_landing, 'current_release') as release:
            release.return_value = ('1.2.3', 'Maimi.exe', 8192)
            html = self.check_policy(production_landing.download(req))
            self.assertIn('当前 Windows 账号', html)
            self.assertIn('请联系 IT', html)
            self.assertRegex(html, r'workbench\.css\?v=[0-9a-f]{24}')
            self.assertFalse(Tags(html).find('script'))
            release.return_value = None
            html = self.check_policy(production_landing.download(req))
            self.assertIn('安装包暂未发布', html)
            self.assertNotIn('下载安装包', html)
            self.assertNotIn('当前 Windows 账号', html)

    def test_manual_and_auto_login_keep_the_same_explicit_fallback(self):
        for auto in (False, True):
            response = web_login_entry.signed_out_view(auto, {'Cache-Control': 'no-store'})
            html = self.check_policy(response)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual([a['href'] for a in Tags(html).find('a')], [web_login_entry.LOGIN])
            self.assertEqual(len(Tags(html).find('script')), int(auto))
            self.assertEqual('megmeet.web.iam-attempt.v1' in html, auto)
            if not auto:
                self.assertIn("script-src 'none'", response.headers['content-security-policy'])
