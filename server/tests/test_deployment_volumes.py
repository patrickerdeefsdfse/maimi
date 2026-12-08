import runpy
import unittest
from pathlib import Path

patch = runpy.run_path(str(Path(__file__).resolve().parents[2] / "deploy/kubernetes/unmounted_configmap_volumes.py"))["removal_patch"]


class DeploymentVolumes(unittest.TestCase):
    def test_keeps_init_debug_devices_and_non_config_sources(self):
        volumes = [{"name": name, "configMap": {"name": name}} for name in
                   ("old", "mounted", "init", "device", "debug", "old2")]
        volumes.append({"name": "files", "persistentVolumeClaim": {"claimName": "workspace"}})
        spec = {"volumes": volumes,
                "containers": [{"volumeMounts": [{"name": "mounted"}], "volumeDevices": [{"name": "device"}]}],
                "initContainers": [{"volumeMounts": [{"name": "init"}]}],
                "ephemeralContainers": [{"volumeMounts": [{"name": "debug"}]}]}
        deployment = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"resourceVersion": "10"},
                      "spec": {"template": {"spec": spec}}}
        ops = patch(deployment)
        self.assertEqual(ops[0]["value"], "10")
        self.assertEqual(ops[1]["value"], volumes)
        for op in ops[2:]:
            self.assertEqual(op["op"], "remove")
            volumes.pop(int(op["path"].rsplit("/", 1)[-1]))
        self.assertEqual([v["name"] for v in volumes], ["mounted", "init", "device", "debug", "files"])
        self.assertEqual(patch(deployment), [])
        spec["initContainers"][0]["volumeMounts"].append({"name": "missing"})
        with self.assertRaises(ValueError):
            patch(deployment)
