"""Check the gateway Deployment JSON from stdin using the production render policy."""
import json
import runpy
import sys
from pathlib import Path

check_gateway_mounts = runpy.run_path(str(Path(__file__).resolve().parents[1]/'kustomize/site.py'))['check_gateway_mounts']


if __name__ == "__main__":
    deployment = json.load(sys.stdin)
    if deployment.get("kind") != "Deployment" or deployment["metadata"]["name"] != "gateway":
        raise ValueError("expected the gateway Deployment")
    print(json.dumps(check_gateway_mounts(deployment["spec"]["template"]["spec"])))
