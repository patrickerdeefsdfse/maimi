"""Offline cross-check of Windows QA receipts. No login or distribution actions.

Run with the QA directory, its candidate subdirectory and the actual installer.
The files use the layout of the installer, desktop, model and attachment fixtures.
This supplements the package verifier and does not certify a live employee login.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re


def require(ok, step):
    if not ok:
        raise ValueError(step)


def load(file):
    return json.loads(file.read_bytes())


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def match_proofs(root, checks, required):
    require(required <= checks.keys(), "missing receipt")
    for key, expected in checks.items():
        path = (root / key).resolve(strict=True)
        require(path.is_relative_to(root) and path.is_file(), "receipt location")
        require(digest(path) == expected, "receipt digest")


def check_package(proof, manifest, file):
    version = proof["version"]
    require(re.fullmatch(r"\d+\.\d+\.\d+", version) and version == manifest["version"], "version")
    require(file.name == f"Maimi-Setup-{version}-x64.exe", "installer name")
    record = manifest["files"][file.name]
    require(proof["ok"] and record["bytes"] == proof["bytes"] == file.stat().st_size, "package size")
    require(digest(file) == proof["sha256"] == record["sha256"], "installer digest")
    setup = proof["setup"]
    require(all(setup[k] is True for k in ("fullInstall", "upgrade", "extraDocumentPreserved")), "upgrade")
    require(setup["distinctCases"] >= 72 and setup["crcFiles"] > 0, "installer coverage")
    delta = proof["delta"]
    require(delta["to"] == version and delta["from"] == proof["prior"]
            and delta["sha512Matches"] and delta["plansIdentical"], "delta verification")


def check_progress(doc):
    marks = doc["progress_after"]
    values = [int(marks[k]) for k in ("switch", "before_cleanup", "after_cleanup", "post", "done")]
    require(values == sorted(values) and 0 < values[0] < values[2] <= values[3]
            < values[4] == doc["current_range"], "premature or stalled progress")
    require(doc["fresh_install_success"] and doc["interrupted_upgrade_preserved_prior"]
            and doc["clean_retry_success"], "install retry")


def check_tap(body, count):
    require(re.search(rf"^# pass {count}$", body, re.M) and count > 0, "incomplete desktop tests")
    for name in ("fail", "cancelled", "skipped", "todo"):
        require(re.search(rf"^# {name} 0$", body, re.M), "incomplete desktop tests")
    return re.findall(r"^ok \d+ - (.+)$", body, re.M)


def check_login(doc, proof):
    require(doc["version"] == proof["version"] and doc["installer"] == proof["sha256"], "login build")
    require(doc["synthetic"] and not doc["liveIAM"] and not doc["employeeTraffic"], "isolation")
    ui = doc["ui"]
    for scene in ("first", "proxy", "startupretry2"):
        require(ui[scene]["starts"] == ui[scene]["exchanges"] == 1, "duplicate login")
    for scene in ("outage", "proxy"):
        d = ui[scene]["diagnostics"]
        require(d["offersCopy"] and d["fixedOnly"] and d["checks"] > 0, "diagnostics")
    recovery = ui["outage"]["recovery"]
    require(recovery["historyVisible"] and recovery["opened"] == recovery["exchanges"] == 0,
            "session recovery")
    tag = "b" + proof["version"].rsplit(".", 1)[-1]
    routes = [x for x in doc["transport"].values() if x["tag"] == tag]
    require({(x["route"], x["mode"]) for x in routes} >= {
        (route, mode) for route in ("primary", "system") for mode in ("first", "resume")
    }, "network coverage")
    require(all(x["sessionCount"] == 1 and x["answerMs"] > 0 for x in routes), "capability or first reply")


def check_attachment(doc, proof):
    require(doc["version"] == proof["version"] and doc["installer"] == proof["sha256"], "attachment build")
    for key in ("synthetic", "noRealTraffic", "added", "submitted", "reopened", "historyVisible",
                "documentReference", "memoryUpload", "replyVisibleAfterRestart", "bothLabelsAfterRestart",
                "followupCarriedBothReferences", "followupSingle"):
        require(doc[key] is True, "attachment " + key)
    require(doc["sameBytesAfterRestart"] > 0 and doc["dialogErrors"] == doc["policyErrors"] == 0,
            "attachment recovery")


def check_stream(doc):
    for key in ("normal", "dropped", "badtail", "rejected", "unsupported", "unverified", "model_disabled",
                "known", "early_end", "wait", "malformed", "unavailable", "overload"):
        result = doc[key]
        require(result["calls"] == 1, "duplicate model request")
        if key == "normal":
            require(result["reason"] == "stop", "normal reply")
        else:
            require(result["reason"] == "error" and re.search(r"[\u4e00-\u9fff]", result["shown"]),
                    "missing employee guidance")


def verify(qa, candidate, installer):
    proof = load(candidate / "windows/accept-local.json")
    check_package(proof, load(candidate / "windows/manifest.json"), installer)
    match_proofs(candidate, proof["evidenceSha256"], {"source.tap", "staged.tap", "windows/manifest.json"})
    tests = proof["tests"]
    source = check_tap((candidate / "source.tap").read_text("utf-8-sig"), tests["source"])
    staged = check_tap((candidate / "staged.tap").read_text("utf-8-sig"), tests["staged"])
    require(source == staged and len(source) == tests["source"] == tests["staged"], "different test suites")
    progress = load(qa / "installer/progress-validated.json")
    match_proofs(qa / "installer", progress["receipts"], {"prior/result.json", "candidate/result.json"})
    check_progress(progress)
    patch = proof["version"].rsplit(".", 1)[-1]
    check_login(load(candidate / f"login{patch}.json"), proof)
    attachment = load(qa / "attachment/journey.json")
    match_proofs(qa / "attachment", attachment["receiptHashes"], {"add1/ui-recovery.json", "resume1/ui-recovery.json"})
    check_attachment(attachment, proof)
    check_stream(load(qa / "flow/fixed.json"))
    return dict(version=proof["version"], sha256=proof["sha256"], offline=True, desktopTests=len(source),
                installCases=proof["setup"]["distinctCases"], attachmentResume=True, modelCases=13,
                enterpriseSigned=proof["embeddedSignature"], internalEmployeeLoginVerified=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("qa", "candidate", "installer"):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.qa.resolve(strict=True), args.candidate.resolve(strict=True),
                            args.installer.resolve(strict=True)), indent=2))
