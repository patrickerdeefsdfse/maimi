"""Bing runs with no site packages in a child, even when the gateway has dependencies."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class SearchChildTests(unittest.TestCase):
    def test_standalone_child_rejects_empty_query_before_dns(self):
        program = Path(__file__).resolve().parents[1] / 'gateway' / 'app' / 'connector_search_bing.py'
        environment = {'PATH': os.defpath}
        if os.name == 'nt':
            environment['SYSTEMROOT'] = os.environ['SYSTEMROOT']
        result = subprocess.run(
            [sys.executable, '-I', '-S', '-B', str(program)],
            input=b'{"query":"","count":1}',
            capture_output=True,
            env=environment,
            timeout=5,
            check=True,
        )
        self.assertEqual(json.loads(result.stdout), {'error': 'connector_arguments_invalid', 'status': 400})
