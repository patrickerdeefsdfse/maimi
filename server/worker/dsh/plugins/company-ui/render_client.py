"""Produce the release JS from editable source and authorized image files.

For ordinary changes build in a staging directory, review the newly generated
SHA-256 and update the gateway asset pin. --verify-shipped checks exact release
fidelity, including the original display-only host example.
"""
import argparse
import base64
import hashlib
import ipaddress
import json
import re
from pathlib import Path


def compose_workspace(src, script):
    """Bundle the private UI without dynamic scripts or new public endpoints."""
    def replace_once(data, token, value):
        if data.count(token) != 1:
            raise ValueError("Unexpected workspace marker: " + token.decode("ascii"))
        return data.replace(token, value)

    css = "\n".join((src / name).read_text("utf-8") for name in ("workspace.css", "maimi-seasons.css"))
    ui = replace_once((src / "workspace.js").read_bytes(), b'"{{MAIMI_WORKSPACE_CSS}}"',
                      json.dumps(css, ensure_ascii=False).encode("utf-8"))
    ui = replace_once(ui, b"/*{{MAIMI_CALENDAR_JS}}*/", (src / "maimi-seasons.js").read_bytes())
    return replace_once(script, b"/*{{MAIMI_WORKSPACE_JS}}*/", ui)


def installed_sample_host(installed):
    # Extract only the IPv4 placeholder in the cluster connection form.
    # Brand assets are validated individually; --verify-shipped pins the full result.
    before = "input('host','IP 地址',{placeholder:'例如 ".encode()
    after = b"',inputMode:'decimal'})"
    hosts = re.findall(re.escape(before) + rb"([0-9.]+)" + re.escape(after), installed)
    if len(hosts) != 1:
        raise ValueError("Installed company UI lacks the unique display-only host placeholder")
    return str(ipaddress.IPv4Address(hosts[0].decode("ascii")))


def main():
    parser=argparse.ArgumentParser()
    sources=parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--assets",type=Path)
    sources.add_argument("--installed-client",type=Path,help="Reuse digest-matched brand assets and the validated display-only host example")
    parser.add_argument("--sample-host",help="Override the display-only IPv4 example in an independent build")
    parser.add_argument("--verify-shipped",action="store_true")
    portal = parser.add_mutually_exclusive_group()
    portal.add_argument("--portal-routes",action="store_true",
                        help="Rebuild the pinned gateway client from approved artwork in the isolated worker image")
    portal.add_argument("--portal-assets",type=Path,
                        help="Use byte-verified, same-origin portal artwork for gateway builds")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    if args.portal_routes and not args.verify_shipped:
        parser.error("--portal-routes requires --verify-shipped")
    portal_ui = args.portal_assets is not None or args.portal_routes
    src=Path(__file__).resolve().parent
    spec=json.loads((src/"client-assets.json").read_text("utf-8"))
    script=compose_workspace(src, (src/"client.template.js").read_bytes())
    old=args.installed_client.read_bytes() if args.installed_client else None
    # Portal-only images already contain a pinned same-origin URL, not an
    # embedded SVG. Never derive an asset URL from arbitrary installed JS.
    pinned_portal = (args.portal_routes and old is not None and
                     hashlib.sha256(old).hexdigest() in
                     (spec["legacy_gateway_sha256"], spec["previous_gateway_sha256"],
                      spec["web201_gateway_sha256"], spec["gateway_sha256"]))
    for name,pin in spec["assets"].items():
        if pinned_portal and name == "wordmark.svg":
            route = ("/maimi/web/cosmos/" + pin["portal_sha256"][:20] + "-home-brand.svg").encode("ascii")
            token = b"data:image/svg+xml;base64,{{MAIMI_ASSET:wordmark.svg}}"
            if old.count(route) != 1 or script.count(token) != 1:
                raise ValueError("Unexpected pinned portal wordmark")
            script = script.replace(token, route)
            continue
        if name in ("megmeet-voyage.png", "voyage-ship.webp"):
            body=(src/name).read_bytes()
        elif old is None:
            body=(args.assets/name).read_bytes()
        else:
            mime={"wordmark.svg":"svg+xml","software-icon.png":"png"}[name]
            marker=("data:image/"+mime+";base64,").encode()
            candidates=(base64.b64decode(v,validate=True) for v in
                        re.findall(re.escape(marker)+rb"([A-Za-z0-9+/=]+)",old))
            body=next((v for v in candidates if hashlib.sha256(v).hexdigest()==pin["sha256"]),b"")
        if hashlib.sha256(body).hexdigest()!=pin["sha256"] or len(body)!=pin["bytes"]:
            raise ValueError("Company UI asset mismatch: "+name)
        marker=("{{MAIMI_ASSET:"+name+"}}").encode()
        if script.count(marker)!=1: raise ValueError("Unexpected template marker")
        if portal_ui:
            # All public URLs are already served by the gateway. Preserve the
            # self-contained worker format for installs without the portal.
            public, mime = {
                "wordmark.svg": ("home-brand.svg", "svg+xml"),
                "megmeet-voyage.png": ("home-voyage.png", "png"),
                "voyage-ship.webp": ("voyage-ship.webp", "webp"),
            }[name]
            expected = body.replace(b"\r\n", b"\n") if public.endswith(".svg") else body
            if name == "wordmark.svg" and hashlib.sha256(expected).hexdigest() != pin["portal_sha256"]:
                raise ValueError("Portal wordmark digest mismatch")
            payload = expected if args.portal_routes else (args.portal_assets / public).read_bytes()
            if payload != expected:
                raise ValueError("Portal artwork differs from the approved asset: " + public)
            token = ("data:image/" + mime + ";base64,").encode() + marker
            if script.count(token) != 1:
                raise ValueError("Unexpected inline artwork: " + name)
            route = "/maimi/web/cosmos/" + hashlib.sha256(payload).hexdigest()[:20] + "-" + public
            script = script.replace(token, route.encode("ascii"))
        else:
            script=script.replace(marker,base64.b64encode(body))
    sample_host = args.sample_host
    if sample_host is None:
        sample_host = installed_sample_host(old) if old is not None else "192.0.2.14"
    if script.count(b"{{MAIMI_SAMPLE_HOST}}") != 1:
        raise ValueError("Unexpected host template marker")
    script=script.replace(b"{{MAIMI_SAMPLE_HOST}}",str(ipaddress.IPv4Address(sample_host)).encode())
    if b"{{MAIMI_" in script:
        raise ValueError("Unresolved company UI marker")
    pin=hashlib.sha256(script).hexdigest()
    pin_key = "gateway_sha256" if portal_ui else "release_sha256"
    if args.verify_shipped and pin!=spec[pin_key]: raise ValueError("Shipped JS digest mismatch")
    if not args.output.exists() or args.output.read_bytes() != script:
        with args.output.open("xb") as out:out.write(script)
    print(pin)
if __name__=="__main__":main()
