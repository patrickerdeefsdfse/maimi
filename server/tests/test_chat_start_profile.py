"""Regression checks for a rolling upgrade with older, already-bound chat workspaces."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "manager" / "personal-cloud"))
import k8s_worker_provider as worker
from execution_pool import ExecutionPool, NodeBudget


class ChatStartProfileTests(unittest.TestCase):
    uid = "00000000-0000-4000-a000-000000000023"
    image = "example/worker@sha256:" + "a" * 64

    def provider(self, role):
        admission = worker.ImageAdmission(self.image, self.image, "b" * 64)
        config = worker.Config("example", "instance", self.image, "state", "files",
                               "node", "http://gateway:8080/internal/personal-cloud/model/v1", admission,
                               execution_pool=ExecutionPool((NodeBudget("node", 5000, 32000, 50000, 20),)),
                               pool_role=role)
        return worker.KubernetesWorkerProvider(config, type("UnusedAPI", (), {"request": lambda *_: None})())

    def manifest(self, provider, fast, resource="chat", network="public"):
        spec = worker.WorkerSpec("e" * 32, 1, resource_class=resource, network_mode=network, node_name="node")
        with patch.object(worker, "ISSUE_FAST_CHAT_START", fast):
            return provider.manifests(spec)

    def test_chat_request_and_non_cpu_limits_unchanged(self):
        provider = self.provider("chat")
        for network in ("public", "confidential"):
            old = self.manifest(provider, False, network=network)
            new = self.manifest(provider, True, network=network)
            self.assertEqual(new["pvcs"], old["pvcs"])
            self.assertEqual(new["service"], old["service"])
            self.assertEqual(old["pod"]["metadata"]["labels"], new["pod"]["metadata"]["labels"])
            previous = deepcopy(old["pod"]["spec"])
            changed = previous["containers"][0]
            self.assertEqual(changed["resources"]["requests"]["cpu"], "250m")
            self.assertEqual(changed["resources"]["limits"]["cpu"], "1")
            changed["resources"]["limits"]["cpu"] = "1500m"
            changed["readinessProbe"]["periodSeconds"] = 1
            self.assertEqual(previous, new["pod"]["spec"])

    def test_bound_generations_keep_exact_identity_across_rolling_upgrade(self):
        provider = self.provider("chat")
        for previous in (False, True):
            observed = self.manifest(provider, previous)["pod"]
            observed["metadata"]["uid"] = self.uid
            expected = self.manifest(provider, not previous)["pod"]
            self.assertEqual(provider.verify(expected, observed, terminating=True), self.uid)
            with self.assertRaises(worker.ProviderError):
                provider.verify(expected, observed)
            observed["spec"]["containers"][0]["resources"]["limits"]["cpu"] = "3"
            with self.assertRaises(worker.ProviderError):
                provider.verify(expected, observed, terminating=True)

    def test_execution_profiles_unchanged(self):
        provider = self.provider("execution")
        for resource in ("light", "standard", "office"):
            self.assertEqual(self.manifest(provider, False, resource), self.manifest(provider, True, resource))


if __name__ == "__main__":
    unittest.main()
