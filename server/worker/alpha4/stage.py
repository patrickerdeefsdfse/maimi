"""Assemble the file overlay shared by chat and execution from locked input."""
from pathlib import Path
import shutil
import subprocess
import sys


source = Path(__file__).resolve().parents[1]
root = Path("/tmp/alpha")
runtime = root / "runtime"
vendor = root / "vendor"
overlay = root / "overlay/opt"
install = overlay / "dsh"
install.mkdir(parents=True)
dependencies = install / "node_modules"
shutil.move(runtime / "node_modules", dependencies)
for name in ("package.json", "package-lock.json"):
    shutil.copyfile(runtime / name, install / name)
shutil.copyfile(vendor / "package-lock.json", install / "maimi-genui-lock.json")

# The vendor's dependencies must not participate in native Cordis resolution.
genui = dependencies / "@changfenhuang/dsh-genui"
genui.parent.mkdir(exist_ok=True)
vendor_modules = vendor / "node_modules"
shutil.move(vendor_modules / "@changfenhuang/dsh-genui", genui)
private_modules = genui / "node_modules"
private_modules.mkdir(exist_ok=True)
for item in vendor_modules.iterdir():
    if not item.name.startswith(".") and item.name != "@changfenhuang":
        shutil.move(item, private_modules / item.name)

company = source / "dsh/plugins/company-ui"
for relative in (
    "dsh/plugins/company-ui/package.json",
    "dsh/plugins/managed/policy.mjs",
    "dsh/plugins/managed/profile.mjs",
    "dsh/plugins/managed/r73/package.json",
    "dsh/plugins/managed/r73/policy.mjs",
    "dsh/plugins/managed/r73/genui/package.json",
    "dsh/plugins/managed/r73/genui/index.mjs",
    "dsh/toolkit/adapter/index.mjs",
    "dsh/toolkit/adapter/project-tool-request.mjs",
    "dsh/toolkit/connector-failure.mjs",
    "dsh/toolkit/project-routing.mjs",
    "dsh/toolkit/project-bridge.mjs",
    "dsh/toolkit/enterprise-task-skills.mjs",
    "dsh/company-ppt-template/index.mjs",
    "dsh/company-ppt-template/skills/company-ppt-template/SKILL.md",
    "dsh/company-ppt-template/skills/company-ppt-template/references/template-guide.md",
    "personal-cloud/attachment-bridge.mjs",
    "personal-cloud/task-control-plugin.mjs",
    "personal-cloud/distributed-skills.mjs",
    "personal-cloud/catalog.mjs",
    "personal-cloud/company-workspace-controller.mjs",
    "personal-cloud/workspace-backend.mjs",
    "personal-cloud/enterprise-profile.mjs",
    "personal-cloud/managed-profile.mjs",
    "personal-cloud/native-history-plugin.mjs",
    "personal-cloud/office-kit-bridge.mjs",
    "personal-cloud/official-search-provider.mjs",
    "personal-cloud/search-host.mjs",
    "personal-cloud/search-loopback.mjs",
    "personal-cloud/search-permits.mjs",
    "personal-cloud/remote-execution-plugin.mjs",
    "personal-cloud/task-authority.mjs",
    "personal-cloud/workspace-client/index.mjs",
    "personal-cloud/workspace-client/package.json",
):
    target = overlay / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / relative, target)

shutil.copytree(source / "dsh/toolkit/skills", install / "toolkit/skills")

official = dependencies / "@deepseek-ai"
shutil.copyfile(
    official / "dsh-api-workspace-controller/lib/client.js",
    overlay / "personal-cloud/workspace-client/client.js",
)
subprocess.run([
    sys.executable, "-IB", str(company / "render_client.py"), "--installed-client",
    "/opt/dsh/plugins/company-ui/client.js", "--portal-routes", "--verify-shipped", "--output",
    str(install / "plugins/company-ui/client.js"),
], check=True)
chat = official / "dsh-client-ui-chat/lib/client.js"
patched = chat.with_suffix(".new.js")
subprocess.run([
    sys.executable, "-IB", str(source / "patch-native-chat.py"),
    "--input", str(chat), "--output", str(patched),
], check=True)
patched.replace(chat)
