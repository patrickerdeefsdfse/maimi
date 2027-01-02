"""Assemble the enterprise desktop from two independently pinned Windows installers.

Use configure-site.py on a fresh desktop source copy first. Keep release inputs,
the per-site installer assets and the resulting application outside the source tree.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

from asar_extract import extract
from bundled_display_text import index_bundled_display_text
from document_preview import patch_document_preview
from attachment_leaf import patch_attachment_leaf
from office_table_text import patch_office_table_text
from update_segment import patch_transfer
from cuaguard import restore_default


def load(path):
    return json.loads(path.read_bytes())


def copy(source, destination):
    if source.is_dir():
        shutil.copytree(source, destination, dirs_exist_ok=True)
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)


def open_installer(setup, expected, directory, seven):
    with setup.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Unexpected installer content: {setup.name}")
    directory.mkdir(parents=True, exist_ok=False)
    subprocess.run([seven, "e", setup, "$PLUGINSDIR/app-64.7z", "-o"+str(directory), "-bso0"], check=True)
    result=directory/"unpacked"
    subprocess.run([seven,"x",directory/"app-64.7z","-o"+str(result),"-bso0"],check=True)
    return result


def retained_modules(source, target):
    seen=set()
    def visit(name,parent):
        if name in seen or (target/name/"package.json").is_file():
            return
        if name.startswith("@deepseek-ai/dsh"):
            return
        bases=(parent/"node_modules",source)
        found=next((base/name for base in bases if (base/name/"package.json").is_file()),None)
        if found is None:
            return
        seen.add(name)
        copy(found,target/name)
        pkg=load(found/"package.json")
        for dep in sorted(set(pkg.get("dependencies",{}))|set(pkg.get("optionalDependencies",{}))):
            visit(dep,found)
    for name in ("dsh-better-sidebar","@changfenhuang/dsh-genui","@wxg-prc-cpg/browser-skill-dsh-plugin","yauzl"):
        visit(name,source)


def stage(args):
    repo=Path(__file__).resolve().parents[1]
    cfg=load(repo/"deps/current-windows.json")
    work=args.work.resolve()
    if work.exists():
        raise ValueError("Choose a new build directory")
    binaries=work/"inputs"
    with args.official_setup.open("rb") as stream:
        if base64.b64encode(hashlib.file_digest(stream,"sha512").digest()).decode()!=cfg["officialInstaller"]["sha512"]:
            raise ValueError("Official feed digest differs")
    upstream=open_installer(args.official_setup,cfg["officialInstaller"]["sha256"],binaries/"upstream",args.seven)
    previous=open_installer(args.company_setup,cfg["previousInstaller"]["sha256"],binaries/"previous",args.seven)
    old=previous/"resources/app"
    if load(old/"package.json")["version"]!=cfg["previousInstaller"]["version"]:
        raise ValueError("Company baseline differs")
    target=work/"windows/win-unpacked"
    resources=target/"resources"
    app=resources/"app"
    for item in upstream.iterdir():
        if item.name not in ("resources","DeepSeek Harness.exe"):
            copy(item,target/item.name)
    copy(upstream/"resources/runtime",resources/"runtime")
    for name in ("app-update.yml","tray.ico","icon.png","elevate.exe"):
        copy(previous/"resources"/name,resources/name)
    copy(previous/"Maimi.exe",work/"prepared/windows/electron/electron.exe")
    extract(upstream/"resources/app.asar",app,cfg["release"])
    return overlay(repo,work,target,previous,args.mime_archive,cfg)


def copy_company_modules(repo, app, old):
    # rc2_shell stages the reviewed Pilot only under dsh, before runtime sealing.
    for item in (repo/"shell/maimi").iterdir():
        if item.name == "managed-plugin-source":
            shutil.copytree(item, app/"maimi"/item.name, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("desktop-pilot"))
        elif item.name not in {"local-enterprise","dws","desktop-connectors.mjs","enterprise-users.json"}:
            copy(item,app/"maimi"/item.name)
    managed=Path("dsh/plugins/managed/runtime")
    for name in ("index.mjs","client.js","policy.mjs","package.json","genui","browser","sidebar"):
        copy(old/managed/name,app/managed/name)
        if (repo/"runtime/plugins/managed/runtime"/name).exists():
            copy(repo/"runtime/plugins/managed/runtime"/name,app/managed/name)


def overlay(repo,work,target,previous,mime_archive,cfg):
    app=target/"resources/app"
    old=previous/"resources/app"
    packaged=load(app/"package.json")
    if (packaged.get("dshBuildCommit")!=cfg["binaryCommit"] or packaged.get("dshBuildDirty") is not False
            or packaged.get("version")!=cfg["release"]):
        raise ValueError("Official desktop build commit differs")
    release=load(app/"dsh/desktop-runtime.json")["release"]
    metadata=cfg["releaseMetadata"]
    if release.get("version")!=cfg["release"] or any(release.get(key)!=metadata[key]
            for key in ("hostProtocolVersion","nodeVersion","pnpmVersion")):
        raise ValueError("Unexpected Windows runtime metadata")
    for name,key in (("package.json","runtimeManifestSha256"),
                     ("node_modules/@deepseek-ai/dsh-desktop-host/package.json","hostManifestSha256")):
        if hashlib.sha256((app/"dsh"/name).read_bytes()).hexdigest()!=metadata[key]:
            raise ValueError(f"Unexpected desktop manifest: {name}")
    shell = repo/"shell/package.json"
    for name, expected in load(shell)["dependencies"].items():
        if load(app/"node_modules"/name/"package.json").get("version") != expected:
            raise ValueError(f"Windows shell dependency differs from the installer: {name}")
    copy(shell,app/"package.json")
    copy_company_modules(repo,app,old)
    for item in (repo/"shell/renderer").iterdir():
        if item.name!="update-dialog.rc2.css":
            copy(item,app/"renderer"/item.name)
    copy(repo/"shell/renderer/update-dialog.rc2.css",app/"renderer/update-dialog.css")
    # The application mark is supplied by the company renderer package.
    copy(repo/"shell/renderer/maimi-icon.png",target/"resources/icon.png")
    retained_modules(old/"dsh/node_modules",app/"dsh/node_modules")
    input_guard = restore_default(app / "dsh")
    preview = patch_document_preview(app / "dsh")
    attachment_leaf = patch_attachment_leaf(app / "dsh")
    office_table_text = patch_office_table_text(app / "dsh")
    patch_transfer(app / "dsh")
    labels = index_bundled_display_text(app / "dsh")
    pin=load(repo/"deps/pins.json")["mime"]["sha512"]
    with mime_archive.open("rb") as stream:
        if base64.b64encode(hashlib.file_digest(stream,"sha512").digest()).decode()!=pin:
            raise ValueError("MIME dependency differs")
    with tarfile.open(mime_archive) as archive:
        archive.extractall(work/"source-assets/mime",filter="data")
    with (work/"inputs.json").open("w",encoding="utf8") as report:
        json.dump({"upstream":cfg["officialInstaller"]["sha256"],"baseline":cfg["previousInstaller"]["sha256"],"inputGuard":input_guard,"preview":preview,"attachmentLeaf":attachment_leaf,"officeTableText":office_table_text,"displayIndex":labels},report)
    return target,previous

if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work",required=True,type=Path)
    ap.add_argument("--official-setup",required=True,type=Path)
    ap.add_argument("--company-setup",required=True,type=Path)
    ap.add_argument("--mime-archive",required=True,type=Path)
    ap.add_argument("--seven",default="7z")
    target,previous=stage(ap.parse_args())
    print(target,previous,sep="\n")
