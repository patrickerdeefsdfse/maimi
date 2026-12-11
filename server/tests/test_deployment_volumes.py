import runpy
import json
import tempfile
import unittest
from pathlib import Path

patch = runpy.run_path(str(Path(__file__).resolve().parents[2] / "deploy/kubernetes/unmounted_configmap_volumes.py"))["removal_patch"]
site = runpy.run_path(str(Path(__file__).resolve().parents[2] / "deploy/kustomize/site.py"))


class DeploymentVolumes(unittest.TestCase):
    def test_gateway_rejects_program_mounts_and_keeps_one_frozen_sql_key(self):
        mount = {"name": "old-migration", "mountPath": "/app/migrations/004_tokenkey_default_model.sql",
                 "subPath": "frozen.sql", "readOnly": True}
        items = [{"key": "migration", "path": "frozen.sql"}]
        spec = {"volumes": [{"name": "old-migration", "secret": {"items": items}}],
                "containers": [{"name": "gateway", "volumeMounts": [mount]}]}
        self.assertEqual(site["check_gateway_mounts"](spec)["historical_sql_mounts"], 1)
        items.append({"key": "other", "path": "other"})
        with self.assertRaises(ValueError):
            site["check_gateway_mounts"](spec)
        for path in ("/app", "/app/app/logic.py", "//app/app/logic.py", "/app/app/../app/logic.py"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                mount["mountPath"] = path
                site["check_gateway_mounts"](spec)

    def test_site_render_checks_bound_gateway_mount_paths(self):
        name = "maimi-production/Deployment/gateway"
        pointer = "/spec/template/spec/containers/0/volumeMounts/0/mountPath"
        deployment = {"spec": {"template": {"spec": {"volumes": [{"name": "settings", "secret": {}}],
                      "containers": [{"name": "gateway", "volumeMounts": [{"name": "settings",
                      "mountPath": "/run/settings", "readOnly": True, "subPath": "key"}]}]}}}}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            file = source / "base" / (name + ".json")
            file.parent.mkdir(parents=True)
            file.write_text(json.dumps(deployment))
            (source / "bindings.json").write_text(json.dumps({name: [pointer]}))
            values = root / "private.json"
            values.write_text(json.dumps({name: {pointer: "/app/app/logic.py"}}))
            values.chmod(0o600)
            with self.assertRaises(ValueError):
                site["render"](source, values, root / "output")
            self.assertFalse((root / "output").exists())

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
