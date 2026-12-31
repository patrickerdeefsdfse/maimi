"""Rebuild the worker overlay locally from the gateway-format client."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SERVER = Path(__file__).resolve().parents[1]
UI = SERVER / "worker/dsh/plugins/company-ui"
APP = SERVER / "gateway/app"


class PortalBuild(unittest.TestCase):
    def test_pinned_gateway_client_is_a_valid_docker_build_parent(self):
        spec = json.loads((UI / "client-assets.json").read_bytes())
        brand = (APP / "portal_theme/home-brand.svg").read_bytes()
        self.assertEqual(hashlib.sha256(brand).hexdigest(), spec["assets"]["wordmark.svg"]["portal_sha256"])
        with tempfile.TemporaryDirectory() as tmp:
            installed = APP / "company-ui-rc5.js"
            output = Path(tmp) / "client.js"
            result = self.render(installed, output)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(output.read_bytes(), installed.read_bytes())
            self.assertEqual(result.stdout.strip(), spec["gateway_sha256"])

    def test_same_route_with_unrecognized_parent_or_unverified_target_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = APP / "company-ui-rc5.js"
            copy = Path(tmp) / "unknown.js"
            copy.write_bytes(source.read_bytes() + b"\n")
            output = Path(tmp) / "client.js"
            for installed, verify in [(copy, True), (source, False)]:
                with self.subTest(verify=verify):
                    self.assertNotEqual(self.render(installed, output, verify=verify).returncode, 0)
                    self.assertFalse(output.exists())

    @staticmethod
    def render(installed, output, *, verify=True):
        cmd = [sys.executable, "-IB", str(UI / "render_client.py"), "--portal-routes",
               "--installed-client", str(installed), "--output", str(output)]
        if verify:
            cmd.append("--verify-shipped")
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20)
