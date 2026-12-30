"""Deterministic local preview adjustments to pinned Windows DSH renderer modules."""
import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

# Match the exact client before changing it. A DSH upgrade requires explicit review.
ORIGINAL = {
    "sidebar-documentpreview": "dcf3d10477c8a5128b7a4538c01a3e0dd75a540da0bb5b4e2bb1c38a57a067c9",
    "open-in-app": "e3c23896dc9d71ef42c1585fcb51f0c2be400858e0a80ec1d1adddd48b8a3883",
    "deliverables": "02a980960e67a82417206a318a8e80d9c81add8922ec0b12ba8b6d3e98dfcfea",
}
PATCHED = {
    "sidebar-documentpreview": "eb4bbad103275880da40e821387a3a6455f7ca9601371aed272af8612b173cd6",
    "open-in-app": "eca4de15a637c51b3e08bd6b2942c4891027d901d9ff9ec32b233607dd87a878",
    "deliverables": "ed748dceda9d38003fe68c278cfbb3840bb278a7c18af8577d0ed375425456fb",
}
DOCUMENT = r"/\.(?:docx|xlsx|pptx|pdf|txt)$/i.test"


def replace(source: str, before: str, after: str) -> str:
    if source.count(before) != 1:
        raise ValueError(f"Unexpected DSH desktop preview anchor: {before[:60]}")
    return source.replace(before, after)


def transform(name: str, source: str) -> str:
    if name == "sidebar-documentpreview":
        code = Path(__file__).with_name("office-text-preview.mjs").read_text(encoding="utf-8")
        view = "function OfficeFallbackBody(props){"
        source = replace(source, view,
                         "const {maimiWordView,maimiWordFallback}=(()=>{\n" + code.replace("export ", "") +
                         "\nreturn {maimiWordView,maimiWordFallback};})();" + view)
        source = replace(source, "this.convert(file,controller.signal,priority)",
                         "this.convert(file,controller.signal,priority,metadata.value)")
        source = replace(source, "const convert=async(file,signal,priority)=>{",
                         "const convert=async(file,signal,priority,identity)=>{")
        failure = "if(!result.ok&&result.error.code===`document-render/failed`)throw new Error("
        source = replace(source, failure,
                         "if(!result.ok&&priority===`foreground`){const textResult=await maimiWordFallback("
                         "scope.remote.workspaceFiles,file,signal,identity,result.error);"
                         "if(textResult)return textResult}" + failure)
        loading = ("if(file===void 0)return(0,react_jsx_runtime.jsx)(LoadingIndicator,{label:t(`loading`)});"
                   "return(0,react_jsx_runtime.jsx)(`div`,{className:OfficeBody_module_css_default.body")
        return replace(source, loading,
                       "if(file?.maimiWord)return maimiWordView(file.maimiWord,request.reload,react_jsx_runtime.jsx);" + loading)
    if name == "deliverables":
        # Keep paths out of slot payloads. Resolve the actual file in the original authorized DSH action.
        for url in ("presentedFileUrl(sessionId,file.seq,file.index)", "changedFileUrl(sessionId,seq,index)"):
            anchor = f"actionUrl:{url},"
            source = replace(source, anchor, anchor + f"maimiDocument:{DOCUMENT}(file.path),")
        return source
    if name != "open-in-app":
        raise ValueError(name)
    # Don't let a stalled association lookup block the reveal command indefinitely.
    source = replace(source,
                     "query(target,controller.signal).then(apps=>{if(!controller.signal.aborted)"
                     "created.state.set({apps:apps??[],loading:false,failed:apps===null})})",
                     "const done=apps=>{if(!controller.signal.aborted)created.state.set("
                     "{apps:apps??[],loading:false,failed:apps===null})};"
                     "const timer=setTimeout(()=>{done(null);controller.abort()},8000);"
                     "const clear=()=>clearTimeout(timer);controller.signal.addEventListener('abort',clear,{once:true});"
                     "query(target,controller.signal).then(done,()=>done(null)).finally(clear)")
    for apps, allowed in (("apps", DOCUMENT + "(props.absolutePath)"), ("association.apps", "props.maimiDocument")):
        prefix = "OpenTargetButton,{kind:`file`,"
        source = replace(source, prefix + "applications:" + apps,
                         prefix + "maimiDocument:" + allowed + ",applications:" + apps)
    # The explicit user action reuses DSH's native system default action. Keep reveal as primary.
    select = "const onMenuSelect=(0,react.useCallback)(id=>{"
    route = "run(id===`reveal`?{kind:`reveal`}:{kind:`application`,id:id.slice(4)})}"
    source = replace(source, select + route + ",[run]);",
                     select + "if(id===`mm-retry`){props.refresh?.();return}"
                     "if(id===`mm-default`){if(props.failed&&props.maimiDocument&&kind===`file`)"
                     "run({kind:`default`});return}" + route + ",[run,props.refresh,props.failed,props.maimiDocument,kind]);")
    warning = "...props.failed?[{id:`unavailable`,label:t(`path.appsError`),disabled:true}]:[]"
    return replace(source, warning, warning +
                   ",...props.failed&&kind===`file`&&props.maimiDocument?[{id:`mm-default`,label:`通过系统默认应用打开`}]:[]"
                   ",...props.failed&&props.refresh?[{id:`mm-retry`,label:`重试获取应用列表`}]:[]")


def patch_document_preview(dsh: Path) -> dict[str, str]:
    root = dsh.resolve(strict=True)
    pending = {}
    results = {}
    for name, expected in ORIGINAL.items():
        path = root / "node_modules" / "@deepseek-ai" / f"dsh-client-ui-{name}" / "lib" / "client.js"
        if path.resolve(strict=True) != path:
            raise ValueError(f"Refusing linked DSH client path: {name}")
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest == expected:
            patched = transform(name, data.decode("utf-8")).encode("utf-8")
            digest = hashlib.sha256(patched).hexdigest()
            pending[path] = patched
        if digest != PATCHED.get(name):
            raise ValueError(f"Unverified DSH desktop preview client: {name} {digest}")
        results[name] = digest

    # Preflight all three modules before writing. Replace new copies, never edit hard-linked inputs.
    for path, data in pending.items():
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            tmp = Path(handle.name)
        try:
            tmp.write_bytes(data)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dsh", type=Path, help="Staged Windows app/dsh, before plugin indexing and runtime sealing")
    print(json.dumps(patch_document_preview(parser.parse_args().dsh), indent=2))
