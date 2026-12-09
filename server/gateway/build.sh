#!/bin/sh
# Run on the Linux builder. PYTHON_IMAGE may name an approved registry mirror.
set -eu
cd "$(dirname "$0")"
digest=sha256:78387bc3881b8273120a12ebe6c1ab22b018ccc2c9adf565ae1ac9b536e184ea
base=${PYTHON_IMAGE:-python:3.12-slim@$digest}
case "$base" in
  *@"$digest") ;;
  *) echo "Python base does not match the locked digest" >&2; exit 2 ;;
esac
tag=${1:?Pass a new local gateway image tag}
docker build --no-cache --build-arg "PYTHON_IMAGE=$base" -t "$tag" .
docker run --rm --network none "$tag" python -c 'import os, app.main; assert os.getuid() == 10001'
