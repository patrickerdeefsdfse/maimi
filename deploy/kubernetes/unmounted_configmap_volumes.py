"""Read one Deployment JSON on stdin and print its guarded RFC 6902 patch."""
import json
import sys


def removal_patch(deployment):
    if deployment.get("kind") != "Deployment" or deployment.get("apiVersion") != "apps/v1":
        raise ValueError("expected an apps/v1 Deployment")
    spec = deployment["spec"]["template"]["spec"]
    volumes = spec.get("volumes", [])
    names = [item["name"] for item in volumes]
    used = {
        mount["name"]
        for group in ("containers", "initContainers", "ephemeralContainers")
        for container in spec.get(group, [])
        for field in ("volumeMounts", "volumeDevices")
        for mount in container.get(field, [])
    }
    if len(set(names)) != len(names) or not used.issubset(names):
        raise ValueError("invalid volume references")
    unused = [i for i, volume in enumerate(volumes)
              if volume["name"] not in used and "configMap" in volume]
    if not unused:
        return []
    path = "/spec/template/spec/volumes"
    return [
        {"op": "test", "path": "/metadata/resourceVersion", "value": deployment["metadata"]["resourceVersion"]},
        {"op": "test", "path": path, "value": volumes},
        *({"op": "remove", "path": f"{path}/{index}"} for index in reversed(unused)),
    ]


if __name__ == "__main__":
    print(json.dumps(removal_patch(json.load(sys.stdin))))
