"""The standalone public page reader needs no gateway dependencies."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class ReaderChildTests(unittest.TestCase):
    def test_standalone_reader_rejects_loopback_before_dns(self):
        program = Path(__file__).resolve().parents[1] / 'gateway' / 'app' / 'connector_web_reader.py'
        environment = {'PATH': os.defpath}
        if os.name == 'nt':
            environment['SYSTEMROOT'] = os.environ['SYSTEMROOT']
        result = subprocess.run(
            [sys.executable, '-I', '-S', '-B', str(program)],
            input=b'https://127.0.0.1/',
            capture_output=True,
            env=environment,
            timeout=5,
            check=True,
        )
        self.assertEqual(json.loads(result.stdout), {'error': 'web_url_denied'})
