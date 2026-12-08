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
    "personal-cloud/company-workspace-controller.mjs",
    "personal-cloud/enterprise-profile.mjs",
    "personal-cloud/managed-profile.mjs",
    "personal-cloud/native-history-plugin.mjs",
    "personal-cloud/office-kit-bridge.mjs",
    "personal-cloud/remote-execution-plugin.mjs",
    "personal-cloud/task-authority.mjs",
    "personal-cloud/workspace-client/index.mjs",
    "personal-cloud/workspace-client/package.json",
):
    target = overlay / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / relative, target)

official = dependencies / "@deepseek-ai"
shutil.copyfile(
    official / "dsh-api-workspace-controller/lib/client.js",
    overlay / "personal-cloud/workspace-client/client.js",
)
subprocess.run([
    sys.executable, "-IB", str(company / "render_client.py"), "--installed-client",
    "/opt/dsh/plugins/company-ui/client.js", "--verify-shipped", "--output",
    str(install / "plugins/company-ui/client.js"),
], check=True)
chat = official / "dsh-client-ui-chat/lib/client.js"
patched = chat.with_suffix(".new.js")
subprocess.run([
    sys.executable, "-IB", str(source / "patch-native-chat.py"),
    "--input", str(chat), "--output", str(patched),
], check=True)
patched.replace(chat)
