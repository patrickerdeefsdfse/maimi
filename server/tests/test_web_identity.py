"""Branding stays within the browser shell and private app installation assets."""
from io import BytesIO
import json
from types import SimpleNamespace
import unittest

from PIL import Image
from app import web_identity as brand


class WebIdentity(unittest.TestCase):
    def test_shell_only(self):
        body = '<body><article>DeepSeek Harness 预览版</article></body>'
        result = brand.chat_document('<head><title>DeepSeek Harness</title>'
                                     '<link rel="icon" href="/old.svg">'
                                     '<link rel="stylesheet" href="/style.css"></head>' + body)
        self.assertEqual(result.partition('</head>')[2], body)
        self.assertIn('<title>麦格米特 MEGMEET</title>', result)
        self.assertNotIn('old.svg', result)
        self.assertIn('/style.css', result)
        self.assertIn(brand.ICON, result)
        self.assertIn('#eef6ed', result)

    def test_manifest(self):
        response = brand.manifest_response()
        doc = json.loads(response.body)
        self.assertEqual(doc['start_url'], '/maimi/web/')
        self.assertEqual(doc['theme_color'], '#eef6ed')
        self.assertEqual(doc['id'], '/')
        self.assertEqual({'maskable', 'any'}, {item['purpose'] for item in doc['icons']})
        for icon in doc['icons']:
            path = '/' + icon['src'].split('?')[0]
            self.assertEqual(str(brand.ICON_SIZES[path]), icon['sizes'].split('x')[0])

    def test_install_icons(self):
        for path, size in brand.ICON_SIZES.items():
            with self.subTest(path=path):
                req = SimpleNamespace(scope={'path': path}, method='GET')
                get = brand.icon_response(req)
                self.assertIn('private', get.headers['cache-control'])
                self.assertEqual(get.headers['content-type'], 'image/png')
                with Image.open(BytesIO(get.body)) as image:
                    self.assertEqual(image.size, (size, size))
                    self.assertEqual(image.format, 'PNG')
                req.method = 'HEAD'
                head = brand.icon_response(req)
                self.assertEqual(head.body, b'')
                self.assertEqual(int(head.headers['content-length']), len(get.body))

    def test_only_known_icons(self):
        with self.assertRaises(KeyError):
            brand.icon_response(SimpleNamespace(scope={'path':'/other.png'}, method='GET'))
