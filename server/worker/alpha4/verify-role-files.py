"""Verify the role-specific source files after the shared worker overlay is assembled."""
import argparse
import hashlib
from pathlib import Path


# Both entry points load these directly from /opt/personal-cloud. Neither
# image may silently retain an older implementation from its parent.
SHARED_WORKER_FILES = {
    "personal-cloud/attachment-bridge.mjs": "personal-cloud/attachment-bridge.mjs",
    "personal-cloud/task-control-plugin.mjs": "personal-cloud/task-control-plugin.mjs",
}

ROLE_FILES = {
    "chat": {
        **SHARED_WORKER_FILES,
        "personal-cloud/catalog.mjs": "personal-cloud/catalog.mjs",
        "personal-cloud/worker.mjs": "personal-cloud/worker.mjs",
        "personal-cloud/managed-outputs-plugin.mjs": "personal-cloud/managed-outputs-plugin.mjs",
        "personal-cloud/native-attachment-plugin.mjs": "personal-cloud/native-attachment-plugin.mjs",
        "personal-cloud/company-system-prompt.mjs": "personal-cloud/company-system-prompt.mjs",
        "personal-cloud/startup-catalog.mjs": "personal-cloud/startup-catalog.mjs",
        "personal-cloud/startup-listener.mjs": "personal-cloud/startup-listener.mjs",
        "personal-cloud/native-model-scope.mjs": "personal-cloud/native-model-scope.mjs",
        "personal-cloud/native-task-context.mjs": "personal-cloud/native-task-context.mjs",
        "personal-cloud/office-kit-bridge.mjs": "personal-cloud/office-kit-bridge.mjs",
        "dsh/toolkit/session-tools.mjs": "dsh/toolkit/session-tools.mjs",
    },
    "execution": {
        **SHARED_WORKER_FILES,
        "personal-cloud/task-files.mjs": "personal-cloud/task-files.mjs",
        "personal-cloud/execution-rpc-core.mjs": "personal-cloud/execution-rpc-core.mjs",
        "personal-cloud/office-kit-executor.mjs": "personal-cloud/office-kit-executor.mjs",
        "dsh/company-ppt-template/skills/company-ppt-template/scripts/company_ppt.py": "dsh/company-ppt-template/skills/company-ppt-template/scripts/company_ppt.py",
        "personal-cloud/catalog.mjs": "personal-cloud/catalog.mjs",
        "personal-cloud/execution-agent.mjs": "personal-cloud/execution-agent.mjs",
        "personal-cloud/worker.mjs": "execution-overrides/personal-cloud/worker.mjs",
        "dsh/toolkit/session-tools.mjs": "execution-overrides/dsh/toolkit/session-tools.mjs",
    },
}


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_digests(source, role):
    digests = {target: checksum(source / path) for target, path in ROLE_FILES[role].items()}
    # Both roles share the response adapter and the native search bridge.
    # Reject stale modules inherited from either parent image.
    for relative in ("dsh/toolkit/connector-failure.mjs", "dsh/toolkit/adapter/index.mjs",
                     "personal-cloud/official-search-provider.mjs", "personal-cloud/search-host.mjs",
                     "personal-cloud/search-loopback.mjs", "personal-cloud/search-permits.mjs",
                     "personal-cloud/outputs-bridge.mjs"):
        digests[relative] = checksum(source / relative)
    for skill in (source / "dsh/toolkit/skills").glob("*/SKILL.md"):
        digests[skill.relative_to(source).as_posix()] = checksum(skill)
    return digests


def verify(installed, expected):
    for target, digest in expected.items():
        if checksum(installed / target) != digest:
            raise ValueError(f"Worker source checksum mismatch: {target}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=ROLE_FILES)
    parser.add_argument("--installed", type=Path, default=Path("/opt"))
    args = parser.parse_args()
    verify(args.installed, source_digests(Path(__file__).resolve().parents[1], args.role))
