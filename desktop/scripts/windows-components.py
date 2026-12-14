from pathlib import Path
import argparse, hashlib, json, shutil, os

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2)+"\n",encoding="utf8",newline="\n")

def refresh(stage, previous, pins):
    stage, previous=stage.resolve(strict=True),previous.resolve(strict=True)
    if stage==previous or (stage/"resources/app/dsh/node_modules/@deepseek-ai/dsh/package.json").is_file() is False:
        raise ValueError("A distinct, unpacked candidate is required")
    def subst(relative, source=None):
        old=previous/(relative if source is None else source)
        dest=(stage/relative).resolve()
        if not dest.is_relative_to(stage) or not old.resolve().is_relative_to(previous):
            raise ValueError("Unexpected component path")
        if dest.is_dir():
            shutil.copytree(old,dest,dirs_exist_ok=True)
        else:
            dest.parent.mkdir(parents=True,exist_ok=True)
            if old.is_dir():shutil.copytree(old,dest)
            else:shutil.copyfile(old,dest)
    primary=Path("resources/runtime/primary-runtime")
    dependencies=primary/"dependencies"
    site=dependencies/"python/Lib/site-packages"
    security=pins["windowsSecurityComponents"]
    pillow_version=security["pillowWindowsCP312"]["version"]
    subst(site/"PIL");subst(site/("pillow-"+pillow_version+".dist-info"))
    excluded=stage/site/"pillow-12.3.0.dist-info"
    if excluded.exists():
        if excluded.resolve().parent!=(stage/site).resolve() or excluded.is_symlink():raise ValueError("Unexpected metadata")
        for file in excluded.glob("**/*"):
            if file.is_symlink():raise ValueError("Linked metadata")
        shutil.rmtree(excluded)
    root=Path("resources/app/dsh/node_modules")
    for name,entry in security['npmOverrides'].items():
        dest=stage/root/name/"package.json"
        if not dest.is_file() or json.loads(dest.read_bytes())['version']!=entry['version']:
            subst(root/name)
    for relative,version in security['undiciByInstallPath'].items():
        dest=stage/relative/"package.json"
        if dest.exists() and json.loads(dest.read_bytes())['version']!=version:subst(Path(relative))
    for relative,wanted in security['bundledBrowserAssets'].items():
        dest=stage/relative
        if not dest.exists() or digest(dest)!=wanted:
            if digest(previous/relative)!=wanted:raise ValueError("Unrecognized browser asset")
            subst(Path(relative))
    # Upstream moved the two public replay APIs to separate packages in alpha.4.
    sidebar=stage/root/"dsh-better-sidebar/lib/index.js"
    src=sidebar.read_text('utf8')
    before='import { foldSurface, isSurfaceEligibleType } from "@deepseek-ai/dsh-session/surface";'
    after='import { foldSurface } from "@deepseek-ai/dsh-session-store";\nimport { isSurfaceEligibleType } from "@deepseek-ai/dsh-session/types";'
    if before in src:
        if src.count(before)!=1:raise ValueError("Unexpected sidebar source")
        sidebar.write_text(src.replace(before,after),'utf8',newline='\n')
    elif after not in src:raise ValueError("Unknown sidebar source")
    h=hashlib.sha256()
    for p in sorted((stage/dependencies).rglob("*")):
        if p.is_file():h.update(p.relative_to(stage/primary).as_posix().encode()+b"\0"+bytes.fromhex(digest(p)))
    for path in [stage/primary/"runtime.json",stage/"resources/runtime/versions.json"]:
        if path.is_file():
            info=json.loads(path.read_bytes())
            if 'pythonPackages' in info: info['pythonPackages']['Pillow']=pillow_version
            if 'payloadDigest' in info: info['payloadDigest']=h.hexdigest()
            save(path,info)
    return h.hexdigest()

if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument('stage',type=Path);ap.add_argument('previous',type=Path)
    ap.add_argument('--pins',type=Path,default=Path(__file__).resolve().parents[1]/'deps/pins.json')
    args=ap.parse_args()
    print(refresh(args.stage,args.previous,json.loads(args.pins.read_bytes())))
