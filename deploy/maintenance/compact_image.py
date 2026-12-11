"""Assemble a single-layer OCI artifact from a read-only merged image snapshot.

The input must be the GNU tar export of an immutable image, never a running
container or pod. The original image runtime configuration is preserved.
"""

import argparse
import gzip
import hashlib
import json
import os
import re
import tarfile
import tempfile
from io import BytesIO
from pathlib import Path

OCI = "application/vnd.oci.image."


def packed(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sum_stream(stream):
    value = hashlib.sha256()
    while block := stream.read(1024 * 1024):
        value.update(block)
    return "sha256:" + value.hexdigest()


def add_file(archive, name, stream, size):
    header = tarfile.TarInfo(name)
    header.size = size
    header.mode = 0o644
    archive.addfile(header, stream)


def assemble(directory, image, destination):
    if not re.fullmatch(r"[a-z0-9][a-z0-9._/-]+", image):
        raise ValueError("expected an image repository without tag or digest")
    config = (directory / "config.json").read_bytes()
    configuration = json.loads(config)
    root = directory / "rootfs.tgz"
    with gzip.open(root) as uncompressed:
        diff_id = sum_stream(uncompressed)
    if configuration["rootfs"] != {"type": "layers", "diff_ids": [diff_id]}:
        raise ValueError("export and configuration differ")
    with root.open("rb") as stream:
        layer_id = sum_stream(stream)
    layer = {"mediaType": OCI+"layer.v1.tar+gzip", "size": root.stat().st_size, "digest": layer_id}
    config_id = "sha256:" + hashlib.sha256(config).hexdigest()
    manifest = packed({
        "schemaVersion": 2, "mediaType": OCI+"manifest.v1+json",
        "config": {"mediaType": OCI+"config.v1+json", "size": len(config), "digest": config_id},
        "layers": [layer],
    })
    manifest_id = "sha256:" + hashlib.sha256(manifest).hexdigest()
    image_ref = image + "@" + manifest_id
    descriptor = {
        "mediaType": OCI+"manifest.v1+json", "size": len(manifest), "digest": manifest_id,
        "platform": {"os": configuration["os"], "architecture": configuration["architecture"]},
        "annotations": {"io.containerd.image.name": image_ref, "org.opencontainers.image.ref.name": image_ref},
    }
    metadata = {
        "oci-layout": packed({"imageLayoutVersion": "1.0.0"}),
        "index.json": packed({"schemaVersion": 2, "manifests": [descriptor]}),
        "blobs/sha256/"+config_id.split(":")[1]: config,
        "blobs/sha256/"+manifest_id.split(":")[1]: manifest,
    }
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        output = Path(temporary.name)
    try:
        with tarfile.open(output, "w") as archive:
            for name, data in sorted(metadata.items()):
                add_file(archive, name, BytesIO(data), len(data))
            with root.open("rb") as stream:
                add_file(archive, "blobs/sha256/"+layer_id.split(":")[1], stream, layer["size"])
        os.link(output, destination)
    finally:
        output.unlink(missing_ok=True)
    return {"image": image_ref, "layers": 1, "config": config_id, "diff_id": diff_id, "compressed_bytes": layer["size"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rootfs_directory", type=Path)
    parser.add_argument("repository")
    parser.add_argument("output", type=Path)
    arguments = parser.parse_args()
    print(json.dumps(assemble(arguments.rootfs_directory, arguments.repository, arguments.output)))
