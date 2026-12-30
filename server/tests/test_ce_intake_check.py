"""Synthetic format-check fixtures. No original documents or accounts are used."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'gateway'))
from app import ce_intake_check as check


class IntakeLabels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'object'

    def archive(self, pairs):
        with zipfile.ZipFile(self.path, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for name, data in pairs:
                z.writestr(name, data)

    def test_company_originals_are_not_opened(self):
        self.path.write_bytes(b'%TSD-Header-###%synthetic marker only')
        for kind in ('zip', 'xlsx', 'pdf'):
            outcome = check.inspect_file(self.path, kind)
            self.assertEqual(outcome['status'], 'protected')
            self.assertEqual(outcome['protected'], 1)

    def test_pdf_label_only(self):
        self.path.write_bytes(b'%PDF-1.7\n%%EOF')
        self.assertEqual(check.inspect_file(self.path, 'pdf')['status'], 'recognized')
        self.path.write_bytes(b'%PDF-1.7\n')
        self.assertEqual(check.inspect_file(self.path, 'pdf')['status'], 'incomplete')

    def test_xlsx_container_requires_sheet_structure(self):
        self.archive([('note.txt', 'QA')])
        self.assertEqual(check.inspect_file(self.path, 'xlsx')['status'], 'unknown')
        self.archive([('[Content_Types].xml',''), ('xl/workbook.xml',''), ('xl/worksheets/sheet1.xml','')])
        self.assertEqual(check.inspect_file(self.path, 'xlsx')['status'], 'recognized')

    def test_mixed_entries_are_aggregated_without_details(self):
        self.archive([('fixture-only/', b''), ('fixture-only/图纸.PDF',b'%PDF-1.7\n%%EOF'),
                      ('fixture-only/资料.pdf',b'%TSD-Header-###%'), ('fixture-only/demo.xlsx',b'PK\x03\x04'),
                      ('fixture-only/note.md',b'dummy'), ('fixture-only/test.crdownload',b'partial')])
        result = check.inspect_file(self.path,'zip')
        self.assertEqual(result['status'], 'mixed')
        self.assertEqual(result['total'], 5)
        for key in ('protected','pdf','xlsx','unknown','incomplete'):
            self.assertEqual(result[key], 1)
        self.assertNotIn('fixture-only', json.dumps(result))
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_full_scale_counts_do_not_extract(self):
        self.archive((f'QA/{i}.pdf', b'%PDF-1.4\n%%EOF' if i<190 else b'%TSD-Header-###%') for i in range(1723))
        result = check.inspect_file(self.path, 'zip')
        self.assertEqual((result['protected'],result['pdf'],result['total']),(1533,190,1723))
        self.assertEqual(result['unchecked'], 0)

    def test_limits_and_interrupted_archive(self):
        self.archive([('a.pdf', b'%PDF-'), ('b.pdf', b'%PDF-')])
        with patch.object(check, '_MAX_MEMBERS', 1):
            self.assertEqual(check.inspect_file(self.path, 'zip')['unchecked'], 2)
        with patch.object(check, '_SECONDS', 0):
            self.assertEqual(check.inspect_file(self.path, 'zip')['status'], 'limited')
        self.path.write_bytes(self.path.read_bytes()[:-22])
        self.assertEqual(check.inspect_file(self.path, 'zip')['status'], 'incomplete')

    def test_missing_data_and_unrelated_format(self):
        self.path.write_bytes(b'')
        self.assertEqual(check.inspect_file(self.path, 'zip')['status'], 'incomplete')
        self.path.write_bytes(b'ordinary text')
        self.assertEqual(check.inspect_file(self.path, 'zip')['status'], 'unknown')
