"""Small normal OOXML examples, with reduced resource ceilings for boundary tests."""
import importlib.util
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

script = Path(__file__).resolve().parents[1] / 'worker/dsh/company-ppt-template/skills/company-ppt-template/scripts/company_ppt.py'
spec = importlib.util.spec_from_file_location('company_ppt_limits', script)
ppt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ppt)


class PresentationLimits(unittest.TestCase):
    def test_multilingual_xml_encoding_roundtrip(self):
        for encoding in ('utf-8', 'utf-16', 'utf-16-le', 'utf-16-be'):
            with self.subTest(encoding=encoding):
                xml = '<?xml version="1.0"?><slide><title>麦米</title></slide>'
                source = xml.encode(encoding)
                parsed = ppt.xml(source)
                self.assertEqual(ppt.text(parsed.getElementsByTagName('title')[0]), '麦米')
                self.assertEqual(ppt.xml(ppt.encode(parsed)).documentElement.tagName, 'slide')

    def test_parser_rejects_unsupported_declarations_at_event_boundary(self):
        # Simulate parser callbacks directly. No document with a DTD is needed.
        class Events:
            def Parse(self, data, final):
                self.StartDoctypeDeclHandler('synthetic', None, None, False)
        with patch.object(ppt.expat, 'ParserCreate', return_value=Events()), \
                patch.object(ppt.minidom, 'parseString') as dom:
            with self.assertRaisesRegex(ppt.Invalid, 'XML_UNSUPPORTED'):
                ppt.xml('<slide/>'.encode('utf-16'))
            dom.assert_not_called()

    def test_xml_limit_precedes_dom(self):
        with patch.object(ppt, 'XML_BYTES', 6), patch.object(ppt.minidom, 'parseString') as dom:
            with self.assertRaisesRegex(ppt.Invalid, 'XML_UNSUPPORTED'):
                ppt.xml(b'<slide/>')
            dom.assert_not_called()

    def test_archive_uses_bounded_streaming(self):
        with TemporaryDirectory() as d:
            p = Path(d) / 'fixture.pptx'
            with zipfile.ZipFile(p, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr('slide.xml', b'<slide/>')
                z.writestr('media.png', b'fixture')
            with patch.object(ppt, 'READ_CHUNK', 2), patch.object(zipfile.ZipFile, 'read', side_effect=AssertionError):
                self.assertEqual(ppt.archive(p)['slide.xml'], b'<slide/>')
            for key, ceiling, message in [('XML_BYTES', 7, 'ZIP_MEMBER_TOO_LARGE'),
                                          ('MEMBER_BYTES', 6, 'ZIP_MEMBER_TOO_LARGE'),
                                          ('EXPANDED_BYTES', 14, 'ZIP_EXPANSION_TOO_LARGE'),
                                          ('PACKAGE_BYTES', 32, 'PACKAGE_TOO_LARGE')]:
                with self.subTest(key=key), patch.object(ppt, key, ceiling):
                    with self.assertRaisesRegex(ppt.Invalid, message):
                        ppt.archive(p)

    def test_actual_size_matches_declared_member(self):
        class Fixture:
            def open(self, row):
                return io.BytesIO(b'hello')
        for expected in (4, 6):
            row = zipfile.ZipInfo('media.txt')
            row.file_size = expected
            with self.assertRaisesRegex(ppt.Invalid, 'ZIP_MEMBER_SIZE_MISMATCH'):
                ppt.read_member(Fixture(), row, 20)


if __name__ == '__main__':
    unittest.main()
